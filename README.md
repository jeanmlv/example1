import os
import re
import hashlib
import shutil
import tempfile
from pathlib import Path
from datetime import datetime
from openpyxl import load_workbook
import pandas as pd
import plotly.express as px
import streamlit as st

SHEET = '10_DEPLOYMENTS'
COLUMNS = ['Deployment ID', 'Study ID', 'Study Name', 'Compound', 'Indication',
           'ARGES Hypothesis', 'FPI', 'LPI', 'Induction DBL', 'Maintenance DBL', 'IA', 'ARGES Analysis',
           'ICF', 'Protocol', 'Other', 'Endo', 'SRP', 'SRS', 'PML',
           'ARGES Personnel', 'Other Key Personnel', 'Next steps',
           'Source / Qualifications']
MISSING = {'', '-', '—', 'n/a', 'na', 'nan', 'none', 'not listed'}

def has_value(series):
    return ~series.fillna('').astype(str).str.strip().str.lower().isin(MISSING)

def prepare_deployments(data):
    df = data.get(SHEET, pd.DataFrame()).copy()
    df.columns = df.columns.astype(str).str.strip()
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)
    missing = set(COLUMNS) - set(df.columns)
    if missing:
        st.error('Missing deployment columns: ' + ', '.join(sorted(missing)))
        return pd.DataFrame(columns=COLUMNS)
    df = df.loc[has_value(df['Deployment ID']), COLUMNS].copy()
    for col in COLUMNS:
        df[col] = df[col].map(lambda x: '' if pd.isna(x) else
                              x.strftime('%Y-%m-%d') if hasattr(x, 'strftime') else str(x).strip())
    if df['Deployment ID'].duplicated().any():
        st.error('Deployment IDs must be unique.')
        return pd.DataFrame(columns=COLUMNS)
    return df.reset_index(drop=True)

def apply_study_filters(df, filtered, data):
    all_studies = data.get('01_STUDIES', pd.DataFrame())
    selected = filtered.get('01_STUDIES', pd.DataFrame())
    if 'Study ID' not in all_studies or 'Study ID' not in selected:
        return df
    all_ids = set(all_studies['Study ID'].dropna().astype(str).str.strip())
    ids = set(selected['Study ID'].dropna().astype(str).str.strip())
    if ids == all_ids:
        return df
    if not ids:
        return df.iloc[:0]
    return df[df['Study ID'].isin(ids)].copy()

def render(filtered, data, source=None, *, save_callback=None, source_label="Local workbook", allow_local_write=False):
    st.header('Deployments')
    st.caption('Clinical trial planning, timelines, documentation, key personnel and next steps for ARGES deployments.')
    full = prepare_deployments(data)
    if full.empty:
        st.info('No deployment information is available.')
        return
    df = apply_study_filters(full, filtered, data)
    st.subheader('Deployment Explorer')
    search = st.text_input('Search deployments', key='dep_search', placeholder='Study, compound, indication, hypothesis, personnel...')
    with st.expander('Filter by column', expanded=True):
        columns = st.multiselect('Columns to filter', COLUMNS, key='dep_filter_columns')
        for col in columns:
            values = sorted(df[col].unique().tolist())
            options = ['(Blank)' if v == '' else v for v in values]
            chosen = st.multiselect(col, options, key='dep_filter_' + col)
            if chosen:
                df = df[df[col].isin(['' if v == '(Blank)' else v for v in chosen])]
    if search.strip():
        mask = df.apply(lambda s: s.str.contains(search.strip(), case=False, regex=False)).any(axis=1)
        df = df[mask]
    st.caption(f'{len(df)} of {len(full)} deployment records. Global study filters exclude records without a matching Study ID.')
    if df.empty:
        st.info('No deployments match the current filters.')
        return
    c1,c2,c3,c4,c5 = st.columns(5)
    c1.metric('Deployment records', len(df))
    c2.metric('Protocols identified', int(has_value(df['Study ID']).sum()))
    c3.metric('Induction DBL', int(has_value(df['Induction DBL']).sum()))
    c4.metric('Maintenance DBL', int(has_value(df['Maintenance DBL']).sum()))
    c5.metric('Next steps defined', int(has_value(df['Next steps']).sum()))
    st.caption('DBL metrics count records with a documented value, not necessarily completed database locks.')
    st.subheader('Deployment Inventory')
    tabs = st.tabs(['Complete inventory', 'Timeline', 'Personnel', 'Documentation', 'Next steps'])
    with tabs[0]:
        st.dataframe(df, use_container_width=True, hide_index=True)
    groups = [(['Study Name','Study ID','FPI','LPI','Induction DBL','Maintenance DBL','IA','ARGES Analysis'], 'FPI: First Patient In | LPI: Last Patient In | DBL: Database Lock (Induction / Maintenance) | IA: Interim Analysis'), (['Study Name','SRP','SRS','PML','ARGES Personnel','Other Key Personnel'], None), (['Study Name','ICF','Protocol','Other','Endo'], None), (['Study Name','ARGES Hypothesis','Next steps','Source / Qualifications'], None)]
    for tab,(cols,note) in zip(tabs[1:],groups):
        with tab:
            if note: st.caption(note)
            st.dataframe(df[cols], use_container_width=True, hide_index=True)
    render_editor(df, source, save_callback=save_callback, source_label=source_label, allow_local_write=allow_local_write)
