# Rewrite the function comments in this file in your own words before you submit.
# The assignment treats comments copied from a reference as not understood.

from datetime import timedelta

import pandas as pd

import config
import utils

log = utils.get_logger("gold")

HOURLY_COLUMNS = [
    "observation_date",
    "observation_hr",
    "observation_count",
    "species_count",
    "birds_counted",
]
SPECIES_COLUMNS = [
    "observation_date",
    "species_code",
    "common_name",
    "scientific_name",
    "observation_count",
    "birds_counted",
]
HOTSPOT_COLUMNS = [
    "observation_date",
    "location_id",
    "location_name",
    "latitude",
    "longitude",
    "observation_count",
    "species_count",
    "birds_counted",
]
NOTABLE_COLUMNS = [
    "observation_date",
    "observation_hr",
    "species_code",
    "common_name",
    "location_name",
    "latitude",
    "longitude",
    "bird_count",
    "observation_reviewed",
]


def observation_date_from_path(path):
    """Read observation_date out of a lake path.
    Gold uses that folder date to decide which Silver files are inside the rebuild window."""
    for part in path.split("/"):
        if part.startswith("observation_date="):
            return part.split("=", 1)[1]
    return None


def rebuild_window():
    """Return the observation dates this run rewrites, oldest first.
    Gold has no watermark. Every run rebuilds this short lookback instead."""
    today = utils.now_utc().date()
    start = today - timedelta(days=config.GOLD_REBUILD_DAYS - 1)
    return [
        (start + timedelta(days=offset)).isoformat()
        for offset in range(config.GOLD_REBUILD_DAYS)
    ]


def read_recent_silver(fs, window):
    """Read Silver parquet files for the rebuild window, one file at a time.
    Gold is only allowed to read Silver, and only these days, so older history stays unread."""
    wanted = set(window)
    paths = []
    for day in window:
        prefix = f"{config.SILVER_PATH}/observation_date={day}"
        if not fs.exists(prefix):
            continue
        paths.extend(
            path for path in fs.find(prefix)
            if path.endswith(".parquet") and observation_date_from_path(path) in wanted
        )
    log.info("Dates rebuilt: %s", ", ".join(window))
    log.info("Read %d Silver files", len(paths))
    if not paths:
        log.info("Incoming Silver records: 0")
        return pd.DataFrame()
    frames = [utils.read_parquet(fs, path) for path in sorted(paths)]
    frame = pd.concat(frames, ignore_index=True)
    log.info("Incoming Silver records: %d", len(frame))
    return frame


def explicit_flag(series, expected):
    """True only when a Silver flag is an explicit true or false.
    A missing flag is left alone so Gold does not invent a privacy or validity value."""
    text = series.astype("string").str.strip().str.lower()
    if expected:
        return text.isin(["true", "1"])
    return text.isin(["false", "0"])


def prepare_sightings(frame, window):
    """Keep public, valid sightings whose observation date is inside the window.
    Private coordinates and rejected observations must not reach the dashboard tables."""
    if frame.empty:
        log.info("Dropped for privacy or validity: 0")
        log.info("Dashboard records: 0")
        return frame

    work = frame.copy()
    work["observation_date"] = pd.to_datetime(
        work["observation_date"], errors="coerce"
    ).dt.strftime("%Y-%m-%d")
    work["bird_count"] = pd.to_numeric(work["bird_count"], errors="coerce").astype("Int64")
    work["latitude"] = pd.to_numeric(work["latitude"], errors="coerce")
    work["longitude"] = pd.to_numeric(work["longitude"], errors="coerce")
    if "count_available" not in work.columns:
        work["count_available"] = work["bird_count"].notna()

    missing_date = work["observation_date"].isna()
    if missing_date.any():
        log.warning("Dropped %d rows with no observation date", int(missing_date.sum()))
    work = work.loc[~missing_date]

    private = explicit_flag(work["location_private"], True)
    invalid = explicit_flag(work["observation_valid"], False)
    dropped = int((private | invalid).sum())
    work = work.loc[~private & ~invalid]

    outside = ~work["observation_date"].isin(set(window))
    if outside.any():
        log.info("Dropped %d rows outside the rebuild window", int(outside.sum()))
    work = work.loc[~outside].reset_index(drop=True)
    log.info("Dropped for privacy or validity: %d", dropped)
    log.info("Dashboard records: %d", len(work))
    return work


def with_bird_totals(frame):
    """Copy the frame and blank out bird counts that were never reported.
    A missing eBird count is not zero, so it must not add to a flock total."""
    work = frame.copy()
    if pd.api.types.is_bool_dtype(work["count_available"]):
        available = work["count_available"].fillna(False)
    else:
        available = explicit_flag(work["count_available"], True)
        available = available | (work["count_available"].isna() & work["bird_count"].notna())
    work["birds_for_sum"] = pd.to_numeric(work["bird_count"], errors="coerce").where(available)
    return work


def empty_table(columns):
    """Return a zero-row table with the Gold columns.
    An empty window still needs a stable schema so the CSV export has headers."""
    return pd.DataFrame(columns=columns)


def build_hourly_summary(frame):
    """Count observations, species, and reported birds for each date and hour.
    The dashboard plots this table directly instead of grouping Silver itself."""
    if frame.empty:
        return empty_table(HOURLY_COLUMNS)
    work = with_bird_totals(frame)
    work["observation_hr"] = pd.to_numeric(work["observation_hr"], errors="coerce")
    work = work.loc[work["observation_hr"].notna()].copy()
    if work.empty:
        return empty_table(HOURLY_COLUMNS)
    work["observation_hr"] = work["observation_hr"].astype(int)
    grouped = work.groupby(["observation_date", "observation_hr"], dropna=False)
    result = grouped.size().rename("observation_count").reset_index()
    species = grouped["species_code"].nunique(dropna=True).rename("species_count").reset_index()
    birds = grouped["birds_for_sum"].sum(min_count=1).rename("birds_counted").reset_index()
    result = result.merge(species, on=["observation_date", "observation_hr"], how="left")
    result = result.merge(birds, on=["observation_date", "observation_hr"], how="left")
    result["observation_count"] = result["observation_count"].astype(int)
    result["species_count"] = result["species_count"].astype(int)
    result["birds_counted"] = result["birds_counted"].astype("Int64")
    result = result.sort_values(["observation_date", "observation_hr"]).reset_index(drop=True)
    return result[HOURLY_COLUMNS]


def first_value(series):
    """Return the first non-missing value in a group.
    Hotspot and species names should survive even when another row in the group is blank."""
    valid = series.dropna()
    if valid.empty:
        return pd.NA
    return valid.iloc[0]


def build_species_daily(frame):
    """Count each species once per observation date.
    This is the category breakdown the dashboard shows, already totaled."""
    if frame.empty:
        return empty_table(SPECIES_COLUMNS)
    work = with_bird_totals(frame)
    grouped = work.groupby(["observation_date", "species_code"], dropna=False)
    result = grouped.size().rename("observation_count").reset_index()
    names = grouped.agg(
        common_name=("common_name", first_value),
        scientific_name=("scientific_name", first_value),
    ).reset_index()
    birds = grouped["birds_for_sum"].sum(min_count=1).rename("birds_counted").reset_index()
    result = result.merge(names, on=["observation_date", "species_code"], how="left")
    result = result.merge(birds, on=["observation_date", "species_code"], how="left")
    labels = result["common_name"].astype("string").str.strip()
    missing_name = labels.isna() | (labels == "")
    result.loc[missing_name, "common_name"] = result.loc[missing_name, "species_code"]
    result["observation_count"] = result["observation_count"].astype(int)
    result["birds_counted"] = result["birds_counted"].astype("Int64")
    result = result.sort_values(
        ["observation_date", "observation_count", "common_name"],
        ascending=[True, False, True],
    ).reset_index(drop=True)
    return result[SPECIES_COLUMNS]


def build_hotspot_daily(frame):
    """Count public sightings for each location and date, and keep one coordinate.
    The map reads this table and does not plot individual private checklists."""
    if frame.empty:
        return empty_table(HOTSPOT_COLUMNS)
    work = with_bird_totals(frame)
    grouped = work.groupby(["observation_date", "location_id"], dropna=False)
    result = grouped.size().rename("observation_count").reset_index()
    details = grouped.agg(
        location_name=("location_name", first_value),
        latitude=("latitude", first_value),
        longitude=("longitude", first_value),
        species_count=("species_code", "nunique"),
    ).reset_index()
    birds = grouped["birds_for_sum"].sum(min_count=1).rename("birds_counted").reset_index()
    result = result.merge(details, on=["observation_date", "location_id"], how="left")
    result = result.merge(birds, on=["observation_date", "location_id"], how="left")
    result["observation_count"] = result["observation_count"].astype(int)
    result["species_count"] = result["species_count"].astype(int)
    result["birds_counted"] = result["birds_counted"].astype("Int64")
    result["latitude"] = pd.to_numeric(result["latitude"], errors="coerce")
    result["longitude"] = pd.to_numeric(result["longitude"], errors="coerce")
    result = result.sort_values(
        ["observation_date", "observation_count", "location_name"],
        ascending=[True, False, True],
    ).reset_index(drop=True)
    return result[HOTSPOT_COLUMNS]


def build_notable_sightings(frame):
    """Keep public sightings at or above the configured flock size.
    The summary table is this filtered list, not a calculation the dashboard repeats."""
    if frame.empty:
        return empty_table(NOTABLE_COLUMNS)
    counts = pd.to_numeric(frame["bird_count"], errors="coerce")
    notable = frame.loc[counts.notna() & (counts >= config.NOTABLE_MIN_COUNT)].copy()
    if notable.empty:
        return empty_table(NOTABLE_COLUMNS)
    notable["bird_count"] = counts.loc[notable.index].astype("Int64")
    notable["observation_hr"] = pd.to_numeric(notable["observation_hr"], errors="coerce").astype("Int64")
    labels = notable["common_name"].astype("string").str.strip()
    missing_name = labels.isna() | (labels == "")
    notable.loc[missing_name, "common_name"] = notable.loc[missing_name, "species_code"]
    notable = notable.sort_values(
        ["observation_date", "bird_count"],
        ascending=[True, False],
    ).reset_index(drop=True)
    return notable[NOTABLE_COLUMNS]


def day_folder(table, day):
    """Build the Gold folder for one table and observation date.
    Gold partitions by the day the bird was seen, matching the assignment's event-date rule."""
    return f"{config.GOLD_PATH}/{table}/observation_date={day}"


def remove_day(fs, table, day):
    """Delete one Gold day folder when this run has nothing to keep there.
    Leaving the old file would show a day that the rebuild just decided to drop."""
    folder = day_folder(table, day)
    parquet_path = f"{folder}/part-0.parquet"
    if not fs.exists(parquet_path) and not fs.exists(folder):
        return
    fs.rm(folder, recursive=True)
    log.info("Removed partition %s", folder)


def write_tables(fs, tables, window):
    """Overwrite each Gold day partition inside the window and delete days outside it.
    A retry writes the same days again, so running Gold twice does not stack copies."""
    wanted = set(window)
    for name in config.GOLD_TABLES:
        frame = tables[name]
        written = 0
        for day in window:
            if frame.empty:
                day_frame = frame
            else:
                day_frame = frame.loc[frame["observation_date"].astype(str) == str(day)]
            path = f"{day_folder(name, day)}/part-0.parquet"
            if day_frame.empty:
                remove_day(fs, name, day)
                continue
            fs.makedirs(path.rsplit("/", 1)[0], exist_ok=True)
            utils.write_parquet(fs, path, day_frame)
            written += len(day_frame)
            log.info("Wrote %d records to %s", len(day_frame), path)
        if fs.exists(f"{config.GOLD_PATH}/{name}"):
            stale = set()
            for path in fs.find(f"{config.GOLD_PATH}/{name}"):
                day = observation_date_from_path(path)
                if day and day not in wanted:
                    stale.add(day)
            for day in sorted(stale):
                remove_day(fs, name, day)
        log.info("Records written for %s: %d", name, written)


def export_csvs(fs, tables):
    """Overwrite one flat CSV per Gold table with the full rebuild window.
    Streamlit reads these files and does not open the Parquet partitions."""
    fs.makedirs(config.GOLD_DASHBOARD_PATH, exist_ok=True)
    for name in config.GOLD_TABLES:
        frame = tables[name]
        path = f"{config.GOLD_DASHBOARD_PATH}/{name}.csv"
        utils.write_csv(fs, path, frame)
        log.info("Exported %d records to %s", len(frame), path)
