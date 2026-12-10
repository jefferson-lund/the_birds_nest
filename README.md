# The Birds Nest: Bronze pipeline

The current pipeline implements the Bronze layer. Each run takes a snapshot of recent eBird observations for Utah and saves the response to Azure Data Lake Storage as JSON Lines. Silver, Gold, and the Airflow DAGs are not part of this repo yet.

## Setup

Create two containers in the storage account, birdslake: `bronze` for observations and `meta` for the watermark. Copy `.env.example` to `pipeline/.env` and fill in `STORAGE_ACCOUNT`, `STORAGE_KEY`, and `EBIRD_API_KEY`. The real `.env` is ignored by Git.

From the repository root, install the dependencies and run Bronze:

```powershell
python -m pip install -r requirements.txt
python pipeline/bronze.py
```

## What `bronze.py` does

1. Connects to Azure storage and reads the last successful Bronze pull from `meta/watermarks/ebird_to_bronze.json`. The first run has no watermark.
2. Calls eBird's recent observations endpoint for region `US-UT` with `back=30` on every run. The watermark does not change this request, as there is only observation dates, and no submission dates.
3. Adds a UTC `load_ts` to each returned observation and writes one JSON object per line to a new file under `bronze/ebird/load_date=YYYY-MM-DD/load_hr=HH/`.
4. After the file write succeeds, saves the completion time as the Bronze watermark. If fetching or writing fails, the watermark stays at its previous value.

The Bronze files keep repeated observations across runs. A later Silver layer will handle deduplication. eBird's regional recent endpoint returns only the latest observation for each species in the requested window, so these snapshots are not a complete history of every sighting.

The settings are in `pipeline/config.py`; the API request and Bronze file writer are in `pipeline/bronze_utils.py`; Azure and watermark helpers are in `pipeline/utils.py`.
