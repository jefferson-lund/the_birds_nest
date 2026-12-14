"""
Rebuild the last three days of dashboard tables from Silver.
"""

import utils
import gold_utils


def main():
    fs = utils.get_fs()
    window = gold_utils.rebuild_window()
    frame = gold_utils.read_recent_silver(fs, window)
    frame = gold_utils.prepare_sightings(frame, window)
    tables = {
        "hourly_summary": gold_utils.build_hourly_summary(frame),
        "species_daily": gold_utils.build_species_daily(frame),
        "hotspot_daily": gold_utils.build_hotspot_daily(frame),
        "notable_sightings": gold_utils.build_notable_sightings(frame),
    }
    gold_utils.write_tables(fs, tables, window)
    gold_utils.export_csvs(fs, tables)


if __name__ == "__main__":
    utils.run(main, "gold")
