import json

import config
import utils 

import pandas as pd

log = utils.get_logger("silver")


def get_watermark(fs):
    """Return the latest Bronze load_ts Silver has finished, or None on the first run.
    Silver uses this to skip Bronze data it has already cleaned."""
    return utils.read_watermark(fs, config.SILVER_WATERMARK)


def list_bronze_files(fs):
    """List every JSONL file under the Bronze bird path.
        Bronze writes JSONL today. """
    paths = fs.find(config.BRONZE_PATH)
    return sorted(
        path for path in paths
        if path.endswith(".jsonl") or path.endswith(".json")
    )

def partition_stamp(path):
    """Read load_date and load_hr from a Bronze path.
    Those folders are ingestion time, which decides which folders can hold new rows."""
    load_date = None
    load_hr = None
    for part in path.split("/"):
        if part.startswith("load_date="):
            load_date = part.split("=", 1)[1]
        elif part.startswith("load_hr="):
            load_hr = part.split("=", 1)[1]
    return load_date, load_hr


def partition_could_be_new(path, watermark):
    """Keep a Bronze folder when it is the watermark hour or any later hour.
    A newer file can still land in the same hour as the watermark."""
    if watermark is None:
        return True
    load_date, load_hr = partition_stamp(path)
    if load_date is None or load_hr is None:
        return True
    boundary = (watermark.strftime("%Y-%m-%d"), watermark.strftime("%H"))
    return (load_date, load_hr) >= boundary


def read_bronze_file(fs, path):
    """Read one Bronze file into a list of dicts.
    JSONL is one observation per line. A JSON file is one observation or a list of them."""
    if path.endswith(".jsonl"):
        return utils.read_jsonl(fs, path)
    with fs.open(path, "r") as handle:
        payload = json.load(handle)
    if isinstance(payload, list):
        return payload
    return [payload]


def record_is_new(record, watermark):
    """Keep a row when its load_ts is at or after the watermark.
    A second Bronze file can share that exact ingestion time. Later dedup drops the copy already stored."""
    if watermark is None:
        return True
    load_ts = record.get("load_ts")
    if not load_ts:
        log.warning("Skipping Bronze row with no load_ts")
        return False
    return utils.from_text(load_ts) >= watermark


def read_new_records(fs):
    """Read Bronze observations Silver has not finished processing.
    This is Silver's only input. It does not call the eBird API."""
    watermark = get_watermark(fs)
    log.info("Starting watermark: %s", watermark or "none")
    files = [
        path for path in list_bronze_files(fs)
        if partition_could_be_new(path, watermark)
    ]
    records = []
    for path in files:
        for record in read_bronze_file(fs, path):
            if record_is_new(record, watermark):
                records.append(record)
    log.info("Read %d Bronze files", len(files))
    log.info("Incoming records: %d", len(records))
    return records


STRING_COLUMNS = [
    "species_code",
    "common_name",
    "scientific_name",
    "location_id",
    "location_name",
    "submission_id",
]
BOOLEAN_COLUMNS = [
    "observation_valid",
    "observation_reviewed",
    "location_private",
]


def strip_text(series):
    """Strip spaces and turn blanks into missing values.
    Empty text should not pass the required-field check as a real id."""
    text = series.astype("string").str.strip()
    return text.mask(text == "")


def standardize_bool(series):
    """Turn Bronze true/false values into a nullable boolean column.
    A missing flag stays missing so Gold can tell it from an explicit false."""
    text = series.astype("string").str.strip().str.lower()
    result = pd.Series(pd.NA, index=series.index, dtype="boolean")
    result = result.mask(text.isin(["true", "1"]), True)
    result = result.mask(text.isin(["false", "0"]), False)
    return result


def rejection_reasons(row):
    """Return why a row cannot be cleaned, or an empty list when the row is usable.
    Silver needs a submission, a species, and an observation time to build an id and a partition."""
    reasons = []
    if pd.isna(row["submission_id"]):
        reasons.append("missing submission_id")
    if pd.isna(row["species_code"]):
        reasons.append("missing species_code")
    if pd.isna(row["observation_datetime"]):
        reasons.append("missing observation_datetime")
    return reasons


def clean_records(records):
    """Rename and type Bronze rows into one Silver table.
    Later steps partition and deduplicates this frame, so every column has to be consistent here."""
    columns = list(config.COLUMN_MAP.values())
    frame = pd.DataFrame(records).rename(columns=config.COLUMN_MAP)
    extra = sorted(column for column in frame.columns if column not in columns)
    if extra:
        log.info("Ignoring unmapped Bronze fields: %s", extra)
    frame = frame.reindex(columns=columns)
    for column in STRING_COLUMNS:
        frame[column] = strip_text(frame[column])
    for column in BOOLEAN_COLUMNS:
        frame[column] = standardize_bool(frame[column])
    frame["observation_datetime"] = pd.to_datetime(
        frame["observation_datetime"], errors="coerce"
    )
    if frame["observation_datetime"].dt.tz is not None:
        frame["observation_datetime"] = frame["observation_datetime"].dt.tz_localize(None)
    frame["load_ts"] = pd.to_datetime(frame["load_ts"], utc=True, errors="coerce")
    counts = pd.to_numeric(frame["bird_count"], errors="coerce")
    bad_counts = counts.notna() & ((counts < 0) | (counts % 1 != 0))
    if bad_counts.any():
        log.warning("Cleared bird_count on %d records with a negative or fractional count", int(bad_counts.sum()))
    frame["bird_count"] = counts.mask(bad_counts).astype("Int64")
    frame["latitude"] = pd.to_numeric(frame["latitude"], errors="coerce")
    frame["longitude"] = pd.to_numeric(frame["longitude"], errors="coerce")
    bad_lat = frame["latitude"].notna() & ((frame["latitude"] < -90) | (frame["latitude"] > 90))
    bad_lng = frame["longitude"].notna() & ((frame["longitude"] < -180) | (frame["longitude"] > 180))
    if bad_lat.any():
        log.warning("Cleared latitude on %d records outside -90 to 90", int(bad_lat.sum()))
    if bad_lng.any():
        log.warning("Cleared longitude on %d records outside -180 to 180", int(bad_lng.sum()))
    frame.loc[bad_lat, "latitude"] = pd.NA
    frame.loc[bad_lng, "longitude"] = pd.NA
    reasons = frame.apply(rejection_reasons, axis=1)
    rejected = reasons.map(bool)
    for index in frame.index[rejected]:
        log.warning(
            "Rejected record (%s): submission_id=%s species_code=%s",
            ", ".join(reasons.at[index]),
            frame.at[index, "submission_id"],
            frame.at[index, "species_code"],
        )
    frame = frame.loc[~rejected].reset_index(drop=True)
    log.info("Rejected %d records", int(rejected.sum()))
    log.info("Clean records: %d", len(frame))
    return frame


def add_derived_columns(frame):
    """Add the partition keys and the extra fields Gold can filter on.
    The date and hour come from the local observation time, which is how the Silver folders are named."""
    observed = frame["observation_datetime"]
    frame["observation_date"] = observed.dt.strftime("%Y-%m-%d")
    frame["observation_hr"] = observed.dt.hour.astype("Int64")
    frame["observation_year"] = observed.dt.year.astype("Int64")
    frame["observation_month"] = observed.dt.month.astype("Int64")
    frame["day_of_week"] = observed.dt.day_name()
    frame["is_weekend"] = observed.dt.day_of_week >= 5
    frame["observation_id"] = frame["submission_id"] + "_" + frame["species_code"]
    frame["count_available"] = frame["bird_count"].notna()
    return frame


def deduplicate_records(frame):
    """Keep the newest row for each observation_id.
    Bronze refetches the same birds every run, so one observation can arrive more than once."""
    before = len(frame)
    ordered = frame.sort_values("load_ts")
    deduped = ordered.drop_duplicates("observation_id", keep="last").reset_index(drop=True)
    log.info("Removed %d duplicate records", before - len(deduped))
    return deduped


def partition_pairs(frame):
    """Return the observation date and hour pairs in a table.
    Each pair is one Silver folder this run may have to overwrite."""
    pairs = zip(frame["observation_date"], frame["observation_hr"].astype(int))
    return {(str(date), int(hour)) for date, hour in pairs}



def partition_path(observation_date, observation_hr):
    """Build the single Parquet path for one observation date and hour.
    Silver overwrites this file on each run instead of adding another file beside it."""
    hour = f"{int(observation_hr):02d}"
    return (
        f"{config.SILVER_PATH}/observation_date={observation_date}"
        f"/observation_hr={hour}/part-0.parquet"
    )


def list_silver_files(fs):
    """List Parquet files already stored under the Silver bird path.
    A later run needs those files so it can replace an hour folder in place."""
    if not fs.exists(config.SILVER_PATH):
        return []
    paths = fs.find(config.SILVER_PATH)
    return sorted(path for path in paths if path.endswith(".parquet"))


def stored_copies(fs, frame):
    """Find stored rows for this batch's observation ids that sit in a different hour.
    Those hours have to be rewritten, or the old copy and the new copy would both remain."""
    incoming_paths = {
        partition_path(observation_date, observation_hr)
        for observation_date, observation_hr in partition_pairs(frame)
    }
    observation_ids = set(frame["observation_id"])
    copies = []
    for path in list_silver_files(fs):
        if path in incoming_paths:
            continue
        stored = utils.read_parquet(fs, path)
        if stored.empty or "observation_id" not in stored.columns:
            continue
        matched = stored.loc[stored["observation_id"].isin(observation_ids)]
        if not matched.empty:
            copies.append(matched)
    if not copies:
        return pd.DataFrame()
    return pd.concat(copies, ignore_index=True)


def write_one_partition(fs, frame, observation_date, observation_hr):
    """Overwrite one hour file with its kept rows plus this batch's rows for that hour.
    Birds already in the hour stay. An observation revised into another hour is removed here."""
    path = partition_path(observation_date, observation_hr)
    existing = utils.read_parquet(fs, path) if fs.exists(path) else pd.DataFrame()
    incoming_ids = set(frame["observation_id"])
    if not existing.empty:
        existing = existing.loc[~existing["observation_id"].isin(incoming_ids)]
    incoming_here = frame.loc[
        (frame["observation_date"].astype(str) == str(observation_date))
        & (frame["observation_hr"].astype(int) == int(observation_hr))
    ]
    pieces = [piece for piece in (existing, incoming_here) if not piece.empty]
    if not pieces:
        if fs.exists(path):
            fs.rm(path)
            log.info("Removed empty partition %s", path)
        return 0
    combined = pd.concat(pieces, ignore_index=True)
    combined = combined.reindex(columns=list(frame.columns))
    combined = deduplicate_records(combined)
    fs.makedirs(path.rsplit("/", 1)[0], exist_ok=True)
    utils.write_parquet(fs, path, combined)
    log.info("Wrote %d records to %s", len(combined), path)
    return len(combined)


def write_partitions(fs, frame):
    """Overwrite every Silver hour folder this batch affects.
    Folders outside this batch are left as they are."""
    if frame.empty:
        log.info("Affected partitions: 0")
        log.info("Records written: 0")
        return
    keys = partition_pairs(frame)
    moved = stored_copies(fs, frame)
    if not moved.empty:
        keys.update(partition_pairs(moved))
    written = 0
    for observation_date, observation_hr in sorted(keys):
        written += write_one_partition(fs, frame, observation_date, observation_hr)
    log.info("Affected partitions: %d", len(keys))
    log.info("Records written: %d", written)


def advance_watermark(fs, frame):
    """Save the newest load_ts after every Parquet write has succeeded.
    A failed write must keep the old watermark so the next run processes those rows again."""
    if frame.empty or pd.isna(frame["load_ts"].max()):
        log.info("Watermark unchanged")
        return
    latest = frame["load_ts"].max().to_pydatetime()
    utils.write_watermark(fs, config.SILVER_WATERMARK, latest)
    log.info("Watermark moved to %s", latest)