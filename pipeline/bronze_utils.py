"""
bronze_utils.py
Functions used only by the Bronze layer.
"""

import requests

import config
import utils

log = utils.get_logger("bronze")

def get_watermark(fs):
    """Return the last successful pull time, or None on the first run."""
    return utils.read_watermark(fs, config.BRONZE_WATERMARK)


def fetch_events():
    """Fetch the rolling eBird window, independent of the watermark."""

    ebird_url = f"https://api.ebird.org/v2/data/obs/{config.REGION_CODE}/recent"
    headers = {'X-eBirdApiToken': config.EBIRD_API_KEY}
    params = {'back': config.LOOKBACK_DAYS}
    response = requests.get(ebird_url, headers=headers, params=params, timeout=60)
    response.raise_for_status()                 # non-200 -> exception -> Airflow retry
    observations = response.json()

    log.info("eBird returned %d events", len(observations))
    return observations

def write_events(fs, observations, run_ts):
    """Write the events, untouched except for a load_ts stamp, into this run's
    partition folder with a unique file name for each run."""
    for observation in observations:
        observation["load_ts"] = utils.to_text(run_ts)
    path = (f"{config.BRONZE_PATH}/load_date={run_ts:%Y-%m-%d}/load_hr={run_ts:%H}"
            f"/events_{run_ts:%H%M%S%f}.jsonl")
    utils.write_jsonl(fs, path, observations)
    log.info("Wrote %d lines to %s", len(observations), path)
