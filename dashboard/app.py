"""
Utah bird dashboard. Reads the Gold CSVs only.
"""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import config
import utils


st.set_page_config(page_title="Utah birds", layout="wide")
st.title("Utah birds")
st.caption("Public eBird reports from the last three days. This page reads the Gold CSVs only.")


def read_gold_csv(fs, name):
    path = f"{config.GOLD_DASHBOARD_PATH}/{name}.csv"
    if not fs.exists(path):
        return pd.DataFrame()
    with fs.open(path, "rb") as handle:
        frame = pd.read_csv(handle)
    if frame.empty:
        return frame
    if "observation_date" in frame.columns:
        frame["observation_date"] = frame["observation_date"].astype(str)
    if "observation_hr" in frame.columns:
        frame["observation_hr"] = pd.to_numeric(
            frame["observation_hr"], errors="coerce"
        ).astype("Int64")
    for column in (
        "latitude",
        "longitude",
        "bird_count",
        "observation_count",
        "species_count",
        "birds_counted",
    ):
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame


@st.cache_data(ttl=60, show_spinner=False)
def load_gold_tables():
    fs = utils.get_fs()
    return {name: read_gold_csv(fs, name) for name in config.GOLD_TABLES}


def metric_value(value):
    if pd.isna(value):
        return "n/a"
    return f"{int(value):,}"


def dates_in(frames):
    found = set()
    for frame in frames:
        if frame.empty or "observation_date" not in frame.columns:
            continue
        for value in frame["observation_date"].dropna().astype(str):
            if value and value.lower() != "nan":
                found.add(value)
    return sorted(found)


def for_date(frame, day):
    if frame.empty or "observation_date" not in frame.columns:
        return frame.iloc[0:0]
    return frame.loc[frame["observation_date"].astype(str) == day]


tables = load_gold_tables()
hourly = tables["hourly_summary"]
species = tables["species_daily"]
hotspots = tables["hotspot_daily"]
notable = tables["notable_sightings"]

available_dates = dates_in([hourly, species, hotspots, notable])
if not available_dates:
    st.info("No Gold tables yet. From the repository root, run `python pipeline/gold.py`, then refresh this page.")
    st.stop()

filter_col, species_col = st.columns(2)
with filter_col:
    selected_date = st.selectbox(
        "Observation date",
        available_dates,
        index=len(available_dates) - 1,
    )
with species_col:
    day_species = for_date(species, selected_date)
    species_names = []
    if not day_species.empty and "common_name" in day_species.columns:
        species_names = sorted(day_species["common_name"].dropna().astype(str).unique())
    selected_species = st.selectbox(
        "Species",
        ["All"] + species_names,
        key=f"species-{selected_date}",
    )
    st.caption("Species filters the breakdown and the large-flock table. The day totals stay for every species.")

day_hourly = for_date(hourly, selected_date)
day_hotspots = for_date(hotspots, selected_date)
day_notable = for_date(notable, selected_date)
species_total = int(day_species["species_code"].nunique()) if not day_species.empty else 0
if selected_species != "All" and not day_species.empty:
    day_species = day_species.loc[day_species["common_name"].astype(str) == selected_species]
if selected_species != "All" and not day_notable.empty and "common_name" in day_notable.columns:
    day_notable = day_notable.loc[day_notable["common_name"].astype(str) == selected_species]

observations = int(day_hourly["observation_count"].sum()) if not day_hourly.empty else 0
birds = (
    day_hourly["birds_counted"].sum(min_count=1)
    if not day_hourly.empty and "birds_counted" in day_hourly.columns
    else pd.NA
)
hotspot_total = len(day_hotspots)

obs_col, species_metric_col, birds_col, hotspot_col = st.columns(4)
obs_col.metric("Observations", f"{observations:,}")
species_metric_col.metric("Species", f"{species_total:,}")
birds_col.metric("Birds counted", metric_value(birds))
hotspot_col.metric("Hotspots", f"{hotspot_total:,}")

st.subheader("Activity by hour")
if day_hourly.empty:
    st.info("No hourly totals for this date.")
else:
    chart = day_hourly.loc[day_hourly["observation_hr"].notna()].copy()
    chart["observation_hr"] = chart["observation_hr"].astype(int)
    chart = chart.set_index("observation_hr")[
        ["observation_count", "species_count", "birds_counted"]
    ].reindex(range(24))
    chart["observation_count"] = chart["observation_count"].fillna(0)
    chart["species_count"] = chart["species_count"].fillna(0)
    chart["birds_counted"] = chart["birds_counted"].fillna(0)
    chart = chart.rename(columns={
        "observation_count": "Observations",
        "species_count": "Species",
        "birds_counted": "Birds counted",
    })
    chart.index = [f"{hour:02d}" for hour in chart.index]
    st.line_chart(chart)

breakdown_col, map_col = st.columns(2)
with breakdown_col:
    st.subheader("Species")
    if day_species.empty:
        st.info("No species totals for this selection.")
    else:
        bar = day_species.sort_values("observation_count", ascending=False)
        bar = bar.set_index("common_name")[["observation_count"]]
        bar = bar.rename(columns={"observation_count": "Observations"})
        st.bar_chart(bar)

with map_col:
    st.subheader("Hotspots")
    points = day_hotspots.dropna(subset=["latitude", "longitude"]) if not day_hotspots.empty else day_hotspots
    if points.empty:
        st.info("No public hotspot coordinates for this date.")
    else:
        st.map(points, latitude="latitude", longitude="longitude")
    if not day_hotspots.empty:
        places = day_hotspots.rename(columns={
            "location_name": "Location",
            "observation_count": "Observations",
            "species_count": "Species",
            "birds_counted": "Birds counted",
        })
        st.dataframe(
            places[["Location", "Observations", "Species", "Birds counted"]],
            hide_index=True,
            use_container_width=True,
        )

st.subheader("Large flocks")
st.caption(f"Sightings of at least {config.NOTABLE_MIN_COUNT} birds.")
if day_notable.empty:
    st.info("No large flocks for this selection.")
else:
    show = day_notable.rename(columns={
        "observation_hr": "Hour",
        "common_name": "Species",
        "location_name": "Location",
        "bird_count": "Birds",
        "observation_reviewed": "Reviewed",
    })
    st.dataframe(
        show[["Hour", "Species", "Location", "Birds", "Reviewed"]],
        hide_index=True,
        use_container_width=True,
    )
