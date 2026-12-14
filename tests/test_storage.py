import os
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

import pandas as pd
from fsspec.implementations.local import LocalFileSystem


# Allow tests to import files from the pipeline folder.
sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "pipeline")
)

# Placeholder credentials for local testing only.
os.environ.setdefault("STORAGE_ACCOUNT", "testaccount")
os.environ.setdefault("STORAGE_KEY", "testkey")
os.environ.setdefault("EBIRD_API_KEY", "testkey")

import utils


class TestStorage(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fs = LocalFileSystem()

        self.frame = pd.DataFrame({
            "species_code": ["amerob", "bkcchi", "mallar3"],
            "common_name": [
                "American Robin",
                "Black-capped Chickadee",
                "Mallard"
            ],
            "bird_count": [5, 3, 25]
        })

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_parquet_write_and_read(self):
        path = str(self.root / "observations.parquet")

        utils.write_parquet(self.fs, path, self.frame)

        self.assertTrue(self.fs.exists(path))

        result = utils.read_parquet(self.fs, path)

        pd.testing.assert_frame_equal(self.frame, result)

    def test_parquet_partition_storage(self):
        folder = (
            self.root
            / "silver"
            / "bird_observations"
            / "observation_date=2026-12-13"
            / "observation_hr=08"
        )

        folder.mkdir(parents=True)

        path = str(folder / "part-0.parquet")

        utils.write_parquet(self.fs, path, self.frame)

        self.assertTrue(self.fs.exists(path))

        result = utils.read_parquet(self.fs, path)

        self.assertEqual(len(result), 3)

    def test_read_multiple_parquet_files(self):
        first = str(self.root / "part-0.parquet")
        second = str(self.root / "part-1.parquet")

        utils.write_parquet(self.fs, first, self.frame)
        utils.write_parquet(self.fs, second, self.frame)

        pattern = str(self.root / "*.parquet")

        result = utils.read_parquet_folder(
            self.fs, pattern
        )

        self.assertEqual(len(result), 6)
        self.assertEqual(result["bird_count"].sum(), 66)

    def test_empty_parquet_folder(self):
        pattern = str(self.root / "*.parquet")

        result = utils.read_parquet_folder(
            self.fs, pattern
        )

        self.assertTrue(result.empty)

    def test_parquet_preserves_missing_values(self):
        frame = self.frame.copy()

        frame["bird_count"] = frame["bird_count"].astype(
            "Int64"
        )

        frame.loc[1, "bird_count"] = pd.NA

        path = str(self.root / "missing_values.parquet")

        utils.write_parquet(self.fs, path, frame)

        result = utils.read_parquet(self.fs, path)

        self.assertTrue(
            pd.isna(result.loc[1, "bird_count"])
        )

        pd.testing.assert_frame_equal(frame, result)

    def test_parquet_overwrite(self):
        path = str(self.root / "observations.parquet")

        utils.write_parquet(self.fs, path, self.frame)

        updated = self.frame.copy()
        updated.loc[0, "bird_count"] = 10

        utils.write_parquet(self.fs, path, updated)

        result = utils.read_parquet(self.fs, path)

        self.assertEqual(len(result), 3)
        self.assertEqual(result.loc[0, "bird_count"], 10)

    def test_csv_export(self):
        path = str(self.root / "dashboard.csv")

        utils.write_csv(self.fs, path, self.frame)

        self.assertTrue(self.fs.exists(path))

        result = pd.read_csv(path)

        pd.testing.assert_frame_equal(self.frame, result)

    def test_jsonl_write_and_read(self):
        records = self.frame.to_dict(orient="records")

        path = str(self.root / "observations.jsonl")

        utils.write_jsonl(self.fs, path, records)

        result = utils.read_jsonl(self.fs, path)

        self.assertEqual(records, result)

    def test_timestamp_conversion(self):
        original = datetime(
            2026, 12, 13, 8, 0, 0,
            tzinfo=timezone.utc
        )

        timestamp = utils.to_text(original)
        result = utils.from_text(timestamp)

        self.assertEqual(original, result)


if __name__ == "__main__":
    unittest.main()
