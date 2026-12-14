
"""The Birds Nest: read-only dashboard for the four Gold CSV tables."""
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import pydeck as pdk
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'pipeline'))
import config
import utils

GREEN = '#39765B'
BLUE = '#367C9C'
LABELS = {'hourly_summary': 'Hourly summary', 'species_daily': 'Daily species',
          'hotspot_daily': 'Public locations', 'notable_sightings': 'Large flocks'}
METRICS = {'Observations': 'observation_count', 'Species': 'species_count',
           'Birds counted': 'birds_counted'}

st.set_page_config(page_title='The Birds Nest', page_icon='🐦', layout='wide')
st.title('The Birds Nest')
st.caption('Utah Bird Observation Dashboard | eBird · Azure Data Lake · Gold layer')


@st.cache_data(ttl=60, show_spinner=False)
def load_gold_tables():
    fs = utils.get_fs()
    tables, timestamps = {}, []
    for name in LABELS:
        path = f'{config.GOLD_DASHBOARD_PATH}/{name}.csv'
        with fs.open(path, 'rb') as handle:
            frame = pd.read_csv(handle, dtype={'species_code': 'string', 'location_id': 'string'})
        frame['observation_date'] = pd.to_datetime(frame['observation_date'], errors='coerce').dt.strftime('%Y-%m-%d')
        for column in ('observation_hr', 'latitude', 'longitude', 'bird_count',
                       'observation_count', 'species_count', 'birds_counted'):
            if column in frame:
                frame[column] = pd.to_numeric(frame[column], errors='coerce')
        tables[name] = frame
        modified = fs.info(path).get('last_modified')
        if modified is not None:
            stamp = pd.to_datetime(modified, utc=True, errors='coerce')
            if pd.notna(stamp):
                timestamps.append(stamp)
    return tables, timestamps


def fmt(value):
    return 'N/A' if pd.isna(value) else f'{int(value):,}'


def date_slice(frame, start, end):
    return frame.loc[frame['observation_date'].between(start, end)].copy()


def summary(species, locations):
    cols = st.columns(4)
    values = [('Observations', species['observation_count'].sum()),
              ('Unique species', species['species_code'].nunique()),
              ('Birds counted', species['birds_counted'].sum(min_count=1)),
              ('Public locations', locations['location_id'].nunique())]
    for col, (label, value) in zip(cols, values):
        col.metric(label, fmt(value), border=True)


def species_chart(frame, metric):
    column = METRICS[metric]
    ranked = frame.groupby('species_code', dropna=False).agg(
        common_name=('common_name', 'first'), total=(column, lambda s: s.sum(min_count=1))
    ).reset_index().dropna(subset=['total']).nlargest(15, 'total')
    if ranked.empty:
        st.info('No reported values for this selection.')
        return
    chart = alt.Chart(ranked).mark_bar(color=GREEN, cornerRadiusEnd=3).encode(
        x=alt.X('total:Q', title=metric),
        y=alt.Y('common_name:N', sort='-x', title=None, axis=alt.Axis(labelLimit=220, labelOverlap=False)),
        tooltip=[alt.Tooltip('common_name:N', title='Species'),
                 alt.Tooltip('total:Q', title=metric, format=',.0f')]
    ).properties(height=max(100, len(ranked) * 25))
    st.altair_chart(chart, width='stretch')


def time_chart(frame, x, metric, temporal=False):
    column = METRICS[metric]
    if frame.empty or frame[column].notna().sum() == 0:
        st.info('No reported values for this selection.')
        return
    axis = alt.Axis(format='%b %d', labelAngle=0) if temporal else alt.Axis(labelAngle=0, values=list(range(0, 24, 2)))
    chart = alt.Chart(frame).mark_line(point=True, color=BLUE, invalid='break-paths-show-domains').encode(
        x=alt.X(f'{x}:{"T" if temporal else "Q"}', title='Observation date' if temporal else 'Hour of day', axis=axis),
        y=alt.Y(f'{column}:Q', title=metric, scale=alt.Scale(zero=True)),
        tooltip=[alt.Tooltip(f'{x}:{"T" if temporal else "Q"}', title='Date' if temporal else 'Hour', **({'format': '%b %d, %Y'} if temporal else {})),
                 alt.Tooltip(f'{column}:Q', title=metric, format=',.0f')]
    ).properties(height=270)
    st.altair_chart(chart, width='stretch')


def location_map(frame):
    points = frame.dropna(subset=['latitude', 'longitude']).copy()
    points = points.loc[points['latitude'].between(-90, 90) & points['longitude'].between(-180, 180)]
    if points.empty:
        st.info('No public coordinates for this selection.')
        return
    points['radius'] = 1500 * points['observation_count'].fillna(0).clip(lower=1).pow(0.5)
    points['bird_label'] = points['birds_counted'].map(fmt)
    points['location_name'] = points['location_name'].fillna('Unnamed location')
    layer = pdk.Layer('ScatterplotLayer', points[['longitude', 'latitude', 'radius', 'location_name', 'observation_count', 'species_count', 'bird_label']],
                      get_position='[longitude, latitude]', get_radius='radius',
                      get_fill_color=[57, 118, 91, 175], get_line_color=[255, 255, 255],
                      stroked=True, line_width_min_pixels=1, radius_min_pixels=4,
                      radius_max_pixels=30, pickable=True)
    deck = pdk.Deck(layers=[layer], map_provider='carto', map_style='light',
                    initial_view_state=pdk.ViewState(latitude=39.5, longitude=-111.7, zoom=4.8),
                    tooltip={'text': '{location_name}\nObservations: {observation_count}\nSpecies: {species_count}\nBirds counted: {bird_label}'})
    st.pydeck_chart(deck, height=400)
    st.caption('Marker area scales with the number of observations; hover for details.')


def show_table(frame, columns):
    st.dataframe(frame.rename(columns=columns)[list(columns.values())], hide_index=True, width='stretch')


info, refresh = st.columns([4, 1])
with refresh:
    if st.button('Refresh data', width='stretch'):
        load_gold_tables.clear()
try:
    with st.spinner('Loading Gold data from Azure...'):
        tables, timestamps = load_gold_tables()
except Exception:
    st.error('Unable to load all four Gold CSVs. Check Azure connectivity and whether Gold has completed.')
    st.stop()

hourly = tables['hourly_summary']
species = tables['species_daily']
locations = tables['hotspot_daily']
notable = tables['notable_sightings']
dates = sorted(set().union(*(set(f['observation_date'].dropna()) for f in tables.values())))
if not dates:
    st.info('No Gold observations available yet.')
    st.stop()
with info:
    if timestamps:
        st.caption(f'Latest Gold file update: {max(timestamps).tz_convert("America/Denver"):%b %d, %Y at %I:%M %p %Z}')
    else:
        st.caption('Gold file update time unavailable.')
    st.caption(f'Available dates: {dates[0]} to {dates[-1]} | Local configured rebuild window: {config.GOLD_REBUILD_DAYS} days')


daily_tab, history_tab, explore_tab = st.tabs(['Daily overview', 'Historical trends', 'Explore data'])

with daily_tab:
    date_col, filter_col = st.columns(2)
    day = date_col.selectbox('Observation date', dates, index=len(dates)-1)
    ds = date_slice(species, day, day)
    dl = date_slice(locations, day, day)
    dh = date_slice(hourly, day, day)
    dn = date_slice(notable, day, day)
    names = sorted(ds['common_name'].dropna().unique())
    selected = filter_col.selectbox('Species breakdown and flock filter', ['All species'] + names, key=f'daily-{day}')
    st.caption('Summary, hourly activity and map include all species on the selected date.')
    summary(ds, dl)
    st.subheader('Activity by hour')
    metric = st.radio('Hourly metric', list(METRICS), horizontal=True)
    if dh.empty:
        st.info('No hourly records for this date.')
    else:
        hours = dh.set_index('observation_hr').reindex(range(24)).rename_axis('hour').reset_index()
        hours[['observation_count', 'species_count']] = hours[['observation_count', 'species_count']].fillna(0)
        hours.loc[hours['observation_count'].eq(0), 'birds_counted'] = 0
        time_chart(hours, 'hour', metric)
    left, right = st.columns(2)
    with left:
        st.subheader('Top species')
        rank = st.radio('Rank by', ['Birds counted', 'Observations'], horizontal=True, key='daily-rank')
        species_chart(ds if selected == 'All species' else ds.loc[ds['common_name'].eq(selected)], rank)
    with right:
        st.subheader('Public observation locations')
        location_map(dl)
    st.subheader('Location rankings')
    show_table(dl.sort_values('observation_count', ascending=False), {'location_name': 'Location', 'observation_count': 'Observations', 'species_count': 'Species', 'birds_counted': 'Birds counted'})
    st.subheader('Large flocks')
    st.caption(f'Sightings of at least {config.NOTABLE_MIN_COUNT} birds.')
    if selected != 'All species':
        dn = dn.loc[dn['common_name'].eq(selected)]
    if dn.empty:
        st.info('No large flocks for this selection.')
    else:
        show_table(dn.sort_values('bird_count', ascending=False), {'observation_hr': 'Hour', 'common_name': 'Species', 'location_name': 'Location', 'bird_count': 'Birds', 'observation_reviewed': 'Reviewed'})

with history_tab:
    st.subheader('Observation trends across dates')
    start, end = st.select_slider('Observation date range', options=dates, value=(dates[0], dates[-1])) if len(dates)>1 else (dates[0], dates[0])
    hs = date_slice(species, start, end)
    hl = date_slice(locations, start, end)
    summary(hs, hl)
    st.caption('Unique species and locations are counted once across the selected period. Bird counts are reported totals, not unique individual birds.')
    trend = hs.groupby('observation_date').agg(observation_count=('observation_count', 'sum'), species_count=('species_code', 'nunique'), birds_counted=('birds_counted', lambda s: s.sum(min_count=1))).reset_index()
    trend = trend.set_index('observation_date').reindex(pd.date_range(start, end).strftime('%Y-%m-%d')).rename_axis('observation_date').reset_index()
    trend['observation_date'] = pd.to_datetime(trend['observation_date'])
    trend_metric = st.radio('Daily trend metric', list(METRICS), horizontal=True, key='trend-metric')
    time_chart(trend, 'observation_date', trend_metric, temporal=True)
    st.caption('Dates without records are left missing rather than assumed to be zero.')
    st.subheader('Top species across the selected period')
    historical_rank = st.radio('Rank by', ['Birds counted', 'Observations'], horizontal=True, key='history-rank')
    species_chart(hs, historical_rank)

with explore_tab:
    st.subheader('Explore Gold data')
    table_name = st.selectbox('Gold table', list(LABELS), format_func=LABELS.get)
    frame = tables[table_name]
    selected_dates = st.multiselect('Filter dates (optional)', dates, key='explore-dates')
    if selected_dates:
        frame = frame.loc[frame['observation_date'].isin(selected_dates)]
    search = st.text_input('Search all columns')
    if search.strip():
        matches = frame.astype('string').apply(lambda col: col.str.contains(search.strip(), case=False, regex=False, na=False))
        frame = frame.loc[matches.any(axis=1)]
    st.caption(f'{len(frame):,} rows')
    st.dataframe(frame, hide_index=True, width='stretch')
    st.download_button('Download filtered CSV', frame.to_csv(index=False).encode('utf-8'), file_name=f'{table_name}.csv', mime='text/csv')

with st.expander('About the data'):
    st.markdown('''The regional eBird recent-observations endpoint returns the latest observation for each species in its requested window. Repeated snapshots build a collection of reports, not a complete census or a representative sample of Utah birds. Gold excludes explicitly private locations and invalid observations; unreviewed reports may remain. Unknown bird counts are not zero. Hourly summaries exclude records without an hour. The latest file timestamp is not proof of a completed pipeline run.

**Pipeline:** eBird → Bronze → Silver → Gold → Streamlit''')
