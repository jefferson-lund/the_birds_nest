# The Birds Nest

Medallion pipeline for recent eBird observations in Utah. Bronze stores each API snapshot, Silver stores one clean observation table, and Gold rebuilds the dashboard tables for the last three observation days. Airflow on Azure runs each layer on its own short-lived VM. Streamlit runs on your machine and reads only the Gold CSVs.

## Setup

Use one Azure storage account with hierarchical namespace enabled. Create four containers: `bronze`, `silver`, `gold`, and `meta`.

Copy `.env.example` to `pipeline/.env` and fill in `STORAGE_ACCOUNT`, `STORAGE_KEY`, and `EBIRD_API_KEY`. The real `.env` is ignored by Git.

From the repository root:

```powershell
python -m pip install -r requirements.txt
python pipeline/bronze.py
python pipeline/silver.py
python pipeline/gold.py
streamlit run dashboard/app.py
```

Run Silver after Bronze has written at least one file. Run Gold after Silver has written Parquet. Then open the Streamlit page.

## What `bronze.py` does

1. Connects to Azure storage and reads the last successful Bronze pull from `meta/watermarks/ebird_to_bronze.json`. The first run has no watermark.
2. Calls eBird's recent observations endpoint for region `US-UT` with `back=30` on every run. The watermark does not change this request, as there is only observation dates, and no submission dates.
3. Adds a UTC `load_ts` to each returned observation and writes one JSON object per line to a new file under `bronze/ebird/load_date=YYYY-MM-DD/load_hr=HH/`.
4. After the file write succeeds, saves the completion time as the Bronze watermark. If fetching or writing fails, the watermark stays at its previous value.

Bronze keeps repeated observations across runs. Silver deduplicates them when it overwrites a partition. eBird's regional recent endpoint returns only the latest observation for each species in the requested window, so these snapshots are not a complete history of every sighting.

## What `silver.py` does

Silver reads new Bronze files, cleans and types the rows, and overwrites `silver/bird_observations/observation_date=YYYY-MM-DD/observation_hr=HH/part-0.parquet`. It advances `meta/watermarks/bronze_to_silver.json` only after those writes succeed.

## What `gold.py` does

Gold reads Silver only. It has no watermark. Each run rebuilds the last three UTC observation days and overwrites those day partitions.

1. Read `silver/bird_observations` files whose `observation_date` is inside the three-day window, one Parquet file at a time.
2. Drop private locations and observations marked invalid. Unreviewed rows stay. Missing bird counts stay missing and are not treated as zero.
3. Build four tables: `hourly_summary`, `species_daily`, `hotspot_daily`, and `notable_sightings`. A notable sighting has at least 25 birds (`NOTABLE_MIN_COUNT` in `pipeline/config.py`).
4. Overwrite `gold/<table>/observation_date=YYYY-MM-DD/part-0.parquet` for each day in the window. Delete a Gold day folder that is empty or older than the window.
5. Overwrite one CSV per table at `gold/dashboard/<table>.csv`.

Running Gold again replaces those same files. A failed run leaves the previous Gold files in place because there is no watermark to move.

Rewrite the function comments in `pipeline/gold_utils.py` in your own words before you submit.

## Dashboard

`dashboard/app.py` reads only `gold/dashboard/*.csv`. It shows day totals, hourly activity, a species breakdown, public hotspots, and large flocks. The date and species selectors are the stakeholder filters. The species selector changes the breakdown and the flock table. The day totals stay for every species.

Airflow does not start Streamlit. The Gold VM only runs `python pipeline/gold.py`.

## Airflow on Azure

The DAG files belong in the Airflow DAGs repo, not in this repository. Only Bronze is scheduled (`0 */2 * * *`, `catchup=False`, `max_active_runs=1`). Silver has no schedule and is triggered by Bronze. Gold has no schedule and is triggered by Silver.

`medallion_gold` uses the same ephemeral VM tasks as the other layers:

`create_resource_group` → `create_network` → `create_vm` → `run_gold` → `delete_vm`

- `retries=2` and a retry delay of 5 minutes on every task.
- `delete_vm` uses `trigger_rule="all_done"` so the VM is deleted even when the run fails.
- `run_gold` deletes any previous clone, clones this repo, installs `requirements.txt` with the same interpreter, and runs `python pipeline/gold.py`.
- The VM needs `STORAGE_ACCOUNT`, `STORAGE_KEY`, and `EBIRD_API_KEY`. Airflow stores the storage key as `STORAGE_SECRET_KEY` and exports it as `STORAGE_KEY`. `pipeline/config.py` also reads `EBIRD_API_KEY` on import, so the Gold task has to export that variable too.
- Gold does not trigger another DAG. Streamlit reads the lake after the run.
- The Silver DAG may trigger `medallion_gold` only after `run_silver` has succeeded and `delete_vm` has finished. A failed Silver run must not start Gold.

Settings live in `pipeline/config.py`. Shared lake helpers live in `pipeline/utils.py`.
