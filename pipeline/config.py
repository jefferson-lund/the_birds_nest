"""
config.py
Every setting in one place. Secrets come from environment variables
(copy .env.example to pipeline/.env on your laptop; the DAG sets them on the VM).
"""

import os
from dotenv import load_dotenv

load_dotenv()
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

### GENERIC CONFIG ###########################################################

# Azure storage account with hierarchical namespace ON, and one of its access keys
STORAGE_ACCOUNT = os.environ["STORAGE_ACCOUNT"]
STORAGE_KEY = os.environ["STORAGE_KEY"]


# Where watermark files live. Format for every path is "container/folder".
WATERMARK_PATH = "meta/watermarks"

# One timestamp format for the whole pipeline, always UTC: 2026-11-01T13:00:08Z
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


### BRONZE CONFIG ############################################################

# Only Bronze needs a real key. Silver/Gold can run without it.
EBIRD_API_KEY = os.environ.get("EBIRD_API_KEY", "")
REGION_CODE = "US-UT"  # eBird region code for Utah
BRONZE_PATH = "bronze/ebird"
BRONZE_WATERMARK = "ebird_to_bronze"
LOOKBACK_DAYS = 30  # Fetch the full rolling window on every Bronze run.


### SILVER CONFIG ############################################################

SILVER_PATH = "silver/bird_observations"
SILVER_WATERMARK = "bronze_to_silver"
SILVER_PARTITION_COLUMNS = ["observation_date", "observation_hr"]

COLUMN_MAP = {
    "speciesCode": "species_code",
    "comName": "common_name",
    "sciName": "scientific_name",
    "locId": "location_id",
    "locName": "location_name",
    "obsDt": "observation_datetime",
    "howMany": "bird_count",
    "lat": "latitude",
    "lng": "longitude",
    "obsValid": "observation_valid",
    "obsReviewed": "observation_reviewed",
    "locationPrivate": "location_private",
    "subId": "submission_id",
    "load_ts": "load_ts",
}

### GOLD CONFIG ##############################################################

GOLD_PATH = "gold"
GOLD_TABLES = [
    "hourly_summary",
    "species_daily",
    "hotspot_daily",
    "notable_sightings",
]
GOLD_REBUILD_DAYS = 10  # Gold rebuilds this many recent observation days every run.
GOLD_DASHBOARD_PATH = "gold/dashboard"
NOTABLE_MIN_COUNT = 25  # Smallest flock that lands in notable_sightings.
