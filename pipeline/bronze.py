"""
Save each rolling eBird snapshot as JSONL, partitioned by load time.
"""

import config
import utils
import bronze_utils

log = utils.get_logger("bronze")


def main():
    fs = utils.get_fs()

    previous = bronze_utils.get_watermark(fs)
    log.info("Last successful Bronze pull: %s", previous or "none")

    run_ts = utils.now_utc()
    events = bronze_utils.fetch_events()
    bronze_utils.write_events(fs, events, run_ts)

    # This records successful pulls; the API still gets the full rolling window.
    completed_ts = utils.now_utc()
    utils.write_watermark(fs, config.BRONZE_WATERMARK, completed_ts)
    log.info("Watermark moved to %s. Bronze done.", completed_ts)

if __name__ == "__main__":
    utils.run(main, "bronze")
