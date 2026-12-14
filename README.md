
# The Birds Nest

Medallion pipeline for recent eBird observations in Utah. Bronze stores each API snapshot, Silver stores one clean observation table, and Gold rebuilds the dashboard tables for the last 10 observation days. Airflow on Azure is intended to run each layer on its own short-lived VM. Streamlit runs on your machine and reads only the Gold CSVs.

## Setup

Use one Azure storage account with hierarchical namespace enabled. Create four containers: `bronze`, `silver`, `gold`, and `meta`.

Copy `.env.example` to `pipeline/.env` and fill in `STORAGE_ACCOUNT`, `STORAGE_KEY`, and `EBIRD_API_KEY`. Only Bronze requires a valid eBird API key. The real `.env` is ignored by Git.

From the repository root:

```powershell
python -m pip install -r requirements.txt
python pipeline/bronze.py
python pipeline/silver.py
python pipeline/gold.py
python -m streamlit run dashboard/app.py
```

Windows users can substitute `py` for `python`.

Run Silver after Bronze has written at least one file. Run Gold after Silver has written Parquet. Then open the Streamlit page. Coordinate with the team before running against shared Azure storage.

## What `bronze.py` does

1. Connects to Azure storage and reads the last successful Bronze pull from `meta/watermarks/ebird_to_bronze.json`. The first run has no watermark.
2. Calls eBird's recent observations endpoint for region `US-UT` with `back=30` on every run. The watermark does not change this request.
3. Adds a UTC `load_ts` to each returned observation and writes one JSON object per line to a new file under `bronze/ebird/load_date=YYYY-MM-DD/load_hr=HH/`.
4. After the file write succeeds, saves the completion time as the Bronze watermark. If fetching or writing fails, the watermark stays at its previous value.

Bronze keeps repeated observations across runs. Silver deduplicates them when it overwrites a partition. eBird's regional recent endpoint returns only the latest observation for each species in the requested window, so these snapshots are not a complete history of every sighting.

## What `silver.py` does

Silver reads new Bronze files, cleans and types the rows, adds derived columns, deduplicates observations, and overwrites affected partitions under `silver/bird_observations/observation_date=YYYY-MM-DD/observation_hr=HH/part-0.parquet`. It advances `meta/watermarks/bronze_to_silver.json` only after those writes succeed.

## What `gold.py` does

Gold reads Silver only. It has no watermark. Each run rebuilds the last 10 observation days, as configured by `GOLD_REBUILD_DAYS` in `pipeline/config.py`.

1. Read `silver/bird_observations` files whose `observation_date` is inside the rebuild window, one Parquet file at a time.
2. Drop private locations and observations marked invalid. Unreviewed rows stay. Missing bird counts stay missing and are not treated as zero.
3. Build four tables: `hourly_summary`, `species_daily`, `hotspot_daily`, and `notable_sightings`. A notable sighting has at least 25 birds (`NOTABLE_MIN_COUNT` in `pipeline/config.py`).
4. Overwrite `gold/<table>/observation_date=YYYY-MM-DD/part-0.parquet` for each applicable day. Remove empty or outdated Gold day folders.
5. Overwrite one CSV per table at `gold/dashboard/<table>.csv`.

Running Gold again replaces those same files. A failed run may leave some files updated and others unchanged. A successful rerun rebuilds the configured window.

## Dashboard

`dashboard/app.py` reads only `gold/dashboard/*.csv`. It shows day totals, hourly activity, a species breakdown, public hotspots, and large flocks. The date and species selectors are the stakeholder filters. The species selector changes the breakdown and the flock table. The day totals stay for every species.

Airflow does not start Streamlit. The Gold VM only runs `python pipeline/gold.py`.

## Airflow on Azure

The DAG files belong in the Airflow DAGs repo, not in this repository. Only Bronze is scheduled (`0 */2 * * *`, `catchup=False`, `max_active_runs=1`). Silver has no schedule and is triggered by Bronze. Gold has no schedule and is triggered by Silver.

The intended `medallion_gold` DAG uses the same ephemeral VM tasks as the other layers:

`create_resource_group` → `create_network` → `create_vm` → `run_gold` → `delete_vm`

- `retries=2` and a retry delay of 5 minutes on every task.
- `delete_vm` uses `trigger_rule="all_done"` so cleanup is attempted even when the run fails.
- `run_gold` deletes any previous clone, clones this repo, installs `requirements.txt` with the same interpreter, and runs `python pipeline/gold.py`.
- Airflow stores the storage key as `STORAGE_SECRET_KEY` and exports it as `STORAGE_KEY`. All layers require Azure storage credentials, but only Bronze requires `EBIRD_API_KEY`.
- Gold does not trigger another DAG. Streamlit reads the lake after the run.
- The Silver DAG may trigger `medallion_gold` only after `run_silver` has succeeded and `delete_vm` has finished. A failed Silver run must not start Gold.

The deployed DAGs and their execution must be verified separately in Airflow.

## Automated Testing

The project includes 21 automated tests covering Silver and Gold transformations, layer compatibility, and storage utilities.

- `tests/test_silver_gold.py`: Data cleaning, deduplication, transformations, and Gold analytics.
- `tests/test_storage.py`: JSONL, Parquet, CSV, partition storage, and timestamp handling.

Run the tests from the repository root:

```powershell
python -m unittest discover -s tests -v
```

Windows users can use `py -m unittest discover -s tests -v`.

The tests run locally without requiring live Azure credentials or modifying shared storage. Live Azure and Airflow integration must be tested separately.

## Configuration

Settings live in `pipeline/config.py`. Shared lake helpers live in `pipeline/utils.py`.
