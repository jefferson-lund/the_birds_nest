import os
import sys
import unittest
from pathlib import Path

import pandas as pd

# Test credentials only
os.environ.setdefault("STORAGE_ACCOUNT", "testaccount")
os.environ.setdefault("STORAGE_KEY", "testkey")
os.environ.setdefault("EBIRD_API_KEY", "testkey")

# Allow imports from the pipeline folder
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import config
import silver_utils
import gold_utils


class TestSilverGold(unittest.TestCase):

    def make_record(self, **changes):
        """Create a sample Bronze bird observation."""

        record = {
            "speciesCode": "amerob",
            "comName": "American Robin",
            "sciName": "Turdus migratorius",
            "locId": "L100",
            "locName": "Test Park",
            "obsDt": "2026-12-13 08:30",
            "howMany": 5,
            "lat": 41.73,
            "lng": -111.83,
            "obsValid": True,
            "obsReviewed": True,
            "locationPrivate": False,
            "subId": "S100",
            "load_ts": "2026-12-13T16:00:00Z",
        }

        record.update(changes)
        return record

    def make_silver(self, records):
        """Process sample Bronze records through Silver."""

        frame = silver_utils.clean_records(records)
        frame = silver_utils.add_derived_columns(frame)
        frame = silver_utils.deduplicate_records(frame)

        return frame

    def make_gold(self, records):
        """Process sample records through Silver and Gold."""

        silver = self.make_silver(records)

        return gold_utils.prepare_sightings(
            silver,
            ["2026-12-13"]
        )

    # TEST 1: Pipeline imports
    def test_pipeline_imports(self):
        self.assertTrue(callable(silver_utils.clean_records))
        self.assertTrue(callable(gold_utils.prepare_sightings))

    # TEST 2: Silver cleaning
    def test_silver_cleaning(self):
        records = [
            self.make_record(howMany=5),
            self.make_record(subId="S101", howMany=-2),
            self.make_record(subId="S102", howMany=None),
        ]

        frame = silver_utils.clean_records(records)

        self.assertEqual(len(frame), 3)
        self.assertEqual(frame.iloc[0]["bird_count"], 5)
        self.assertTrue(pd.isna(frame.iloc[1]["bird_count"]))
        self.assertTrue(pd.isna(frame.iloc[2]["bird_count"]))

    # TEST 3: Silver derived columns
    def test_silver_derived_columns(self):
        frame = self.make_silver([self.make_record()])
        row = frame.iloc[0]

        self.assertEqual(row["observation_date"], "2026-12-13")
        self.assertEqual(row["observation_hr"], 8)
        self.assertEqual(row["observation_id"], "S100_amerob")
        self.assertTrue(row["is_weekend"])
        self.assertTrue(row["count_available"])

    # TEST 4: Silver deduplication
    def test_silver_deduplication(self):
        records = [
            self.make_record(howMany=5),
            self.make_record(
                howMany=10,
                load_ts="2026-12-13T18:00:00Z"
            ),
        ]

        frame = self.make_silver(records)

        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["bird_count"], 10)

    # TEST 5: Silver-to-Gold compatibility
    def test_silver_gold_compatibility(self):
        frame = self.make_gold([self.make_record()])

        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["species_code"], "amerob")
        self.assertEqual(frame.iloc[0]["bird_count"], 5)

    # TEST 6: Gold privacy and validity filtering
    def test_gold_filtering(self):
        records = [
            self.make_record(),
            self.make_record(
                subId="S101",
                locationPrivate=True
            ),
            self.make_record(
                subId="S102",
                obsValid=False
            ),
            self.make_record(
                subId="S103",
                obsDt="2026-12-01 08:30"
            ),
        ]

        frame = self.make_gold(records)

        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["submission_id"], "S100")

    # TEST 7: Gold hourly summary
    def test_gold_hourly_summary(self):
        records = [
            self.make_record(howMany=5),
            self.make_record(
                subId="S101",
                howMany=10
            ),
            self.make_record(
                subId="S102",
                speciesCode="houspa",
                comName="House Sparrow",
                sciName="Passer domesticus",
                howMany=3
            ),
        ]

        frame = self.make_gold(records)
        result = gold_utils.build_hourly_summary(frame)

        self.assertEqual(len(result), 1)

        row = result.iloc[0]

        self.assertEqual(row["observation_hr"], 8)
        self.assertEqual(row["observation_count"], 3)
        self.assertEqual(row["species_count"], 2)
        self.assertEqual(row["birds_counted"], 18)

    # TEST 8: Gold daily species summary
    def test_gold_species_daily(self):
        records = [
            self.make_record(howMany=5),
            self.make_record(
                subId="S101",
                howMany=10
            ),
        ]

        frame = self.make_gold(records)
        result = gold_utils.build_species_daily(frame)

        self.assertEqual(len(result), 1)

        row = result.iloc[0]

        self.assertEqual(row["species_code"], "amerob")
        self.assertEqual(row["observation_count"], 2)
        self.assertEqual(row["birds_counted"], 15)

    # TEST 9: Gold daily hotspot summary
    def test_gold_hotspot_daily(self):
        records = [
            self.make_record(howMany=5),
            self.make_record(
                subId="S101",
                howMany=10
            ),
        ]

        frame = self.make_gold(records)
        result = gold_utils.build_hotspot_daily(frame)

        self.assertEqual(len(result), 1)

        row = result.iloc[0]

        self.assertEqual(row["location_id"], "L100")
        self.assertEqual(row["observation_count"], 2)
        self.assertEqual(row["species_count"], 1)
        self.assertEqual(row["birds_counted"], 15)

    # TEST 10: Gold notable sightings
    def test_gold_notable_sightings(self):
        threshold = config.NOTABLE_MIN_COUNT

        records = [
            self.make_record(howMany=threshold - 1),
            self.make_record(
                subId="S101",
                howMany=threshold
            ),
            self.make_record(
                subId="S102",
                howMany=threshold + 10
            ),
        ]

        frame = self.make_gold(records)
        result = gold_utils.build_notable_sightings(frame)

        self.assertEqual(len(result), 2)
        self.assertEqual(
            result["bird_count"].tolist(),
            [threshold + 10, threshold]
        )

    # TEST 11: Missing bird counts
    def test_gold_missing_counts(self):
        records = [
            self.make_record(howMany=5),
            self.make_record(
                subId="S101",
                howMany=None
            ),
        ]

        frame = self.make_gold(records)
        result = gold_utils.build_hourly_summary(frame)

        self.assertEqual(result.iloc[0]["observation_count"], 2)
        self.assertEqual(result.iloc[0]["birds_counted"], 5)

        missing_frame = self.make_gold([
            self.make_record(howMany=None)
        ])

        missing_result = gold_utils.build_hourly_summary(
            missing_frame
        )

        self.assertTrue(
            pd.isna(missing_result.iloc[0]["birds_counted"])
        )

    # TEST 12: Empty datasets
    def test_gold_empty_data(self):
        frame = pd.DataFrame()

        functions = [
            gold_utils.build_hourly_summary,
            gold_utils.build_species_daily,
            gold_utils.build_hotspot_daily,
            gold_utils.build_notable_sightings,
        ]

        for function in functions:
            with self.subTest(function=function.__name__):
                result = function(frame)

                self.assertTrue(result.empty)
                self.assertGreater(len(result.columns), 0)


if __name__ == "__main__":
    unittest.main()
