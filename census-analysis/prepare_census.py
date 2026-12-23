#!/usr/bin/env python3
"""Prepare 2021 Census data for the 'Demographics by catchment' dashboard tab (one-off; outputs are committed).

Reads the raw ABS downloads in census-analysis/raw/ (see README.md for names and URLs) and writes:
    data/sa1_census_2021_vic.csv   SA1_CODE_2021 plus every variable's numerator and denominator counts, and medians
    data/mb_2021_vic.csv           MB_CODE_2021, SA1_CODE_2021, persons, dwellings, x, y (a point inside each mesh
                                   block, EPSG:7899 metres; blank for the ABS's non-spatial mesh blocks)
    data/census_variables.csv      the VARIABLES config below, read by build_encrypted_dashboard.py (Step 10)

Usage:
    python3 census-analysis/prepare_census.py            # raw/ and data/ next to this script
    python3 census-analysis/prepare_census.py --raw-dir somewhere/raw --out-dir somewhere/data
"""
import argparse
import glob
import os
import sys

import geopandas as gpd
import pyogrio
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
VICGRID = 'EPSG:7899'   # GDA2020 Vicgrid (metres), as the district shapefile
VIC_STATE_CODE = '2'

# Raw ABS files (2021 Census, ASGS Edition 3), as downloaded and unzipped into raw/
DATAPACK_GLOB = 'gcp/**/2021Census_{table}_VIC_SA1.csv'                   # 2021_GCP_SA1_for_VIC_short-header.zip
MB_SHP = 'mb/MB_2021_AUST_GDA2020.shp'                                    # MB_2021_AUST_SHP_GDA2020.zip
MB_COUNTS_XLSX = 'Mesh Block Counts, 2021.xlsx'
MB_COUNTS_SHEETS = ['Table 2', 'Table 2.1']                               # Victoria (parts 1 and 2)
SA1_SHP = 'sa1/SA1_2021_AUST_GDA2020.shp'                                 # optional, checks only

OUT_SA1 = 'sa1_census_2021_vic.csv'
OUT_MB = 'mb_2021_vic.csv'
OUT_VARS = 'census_variables.csv'

# ----------------------------------------------------------------------------------------------------------------------
# Variables. Each is a share (numerator / denominator, both counts) or an SA1 median.
#   num, den: DataPack columns as 'TABLE:Column'; a leading '-' subtracts the column (e.g. total minus not stated)
#   basis:    'persons' or 'dwellings': which mesh block count splits an SA1's counts across catchments
#   unit:     how the dashboard shows the value ('%', 'years', '$/week')
# Medians can't be added up: the build takes the person-weighted mean of the SA1 medians ('approx.').
# Column names and universes checked against Metadata/Metadata_2021_GCP_DataPack_R1_R2.xlsx.
# ----------------------------------------------------------------------------------------------------------------------
VARIABLES = {
    'pct_bachelor_plus': dict(
        label='Bachelor degree or higher', type='share', basis='persons', unit='%',
        num=['G43:non_sch_qual_PostGrad_Dgre_P', 'G43:non_sch_qual_Gr_Dip_Gr_Crt_P', 'G43:non_sch_qual_Bchelr_Degree_P'],
        den=['G43:P_15_yrs_over_P'],
        note='Postgraduate, graduate diploma/certificate or bachelor degree / persons aged 15+'),
    'pct_no_post_school': dict(
        label='No non-school qualification', type='share', basis='persons', unit='%',
        num=['G43:P_15_yrs_over_P', '-G49B:P_Tot_Total'],
        den=['G43:P_15_yrs_over_P'],
        note='Persons aged 15+ not counted in G49 (no non-school qualification, or did not say whether they have one) '
             '/ persons aged 15+'),
    'pct_blue_collar': dict(
        label='Blue-collar workers', type='share', basis='persons', unit='%',
        num=['G60B:P_Tot_TechnicTrades_W', 'G60B:P_Tot_Mach_oper_drivers', 'G60B:P_Tot_Labourers'],
        den=['G60B:P_Tot_Tot'],
        note='Technicians and trades workers + machinery operators and drivers + labourers / employed persons 15+'),
    'pct_professional_manager': dict(
        label='Professionals and managers', type='share', basis='persons', unit='%',
        num=['G60B:P_Tot_Professionals', 'G60B:P_Tot_Managers'],
        den=['G60B:P_Tot_Tot'],
        note='Professionals + managers / employed persons 15+'),
    'median_age': dict(
        label='Median age (approx.)', type='median', basis='persons', unit='years',
        num=['G02:Median_age_persons'], den=[], note='SA1 median age of persons'),
    'median_hh_income_weekly': dict(
        label='Median household income (approx.)', type='median', basis='persons', unit='$/week',
        num=['G02:Median_tot_hhd_inc_weekly'], den=[], note='SA1 median total household income, weekly'),
    'median_rent_weekly': dict(
        label='Median rent (approx.)', type='median', basis='persons', unit='$/week',
        num=['G02:Median_rent_weekly'], den=[], note='SA1 median weekly rent (dwellings being rented)'),
    'pct_age_18_34': dict(
        label='Aged 18-34', type='share', basis='persons', unit='%',
        num=['G04A:Age_yr_18_P', 'G04A:Age_yr_19_P', 'G04A:Age_yr_20_24_P', 'G04A:Age_yr_25_29_P', 'G04A:Age_yr_30_34_P'],
        den=['G04B:Tot_P'],
        note='Persons aged 18-34 / total persons'),
    'pct_age_65_plus': dict(
        label='Aged 65 and over', type='share', basis='persons', unit='%',
        num=['G01:Age_65_74_yr_P', 'G01:Age_75_84_yr_P', 'G01:Age_85ov_P'],
        den=['G01:Tot_P_P'],
        note='Persons aged 65+ / total persons'),
    'pct_born_overseas': dict(
        label='Born overseas', type='share', basis='persons', unit='%',
        num=['G01:Birthplace_Elsewhere_P'],
        den=['G01:Birthplace_Australia_P', 'G01:Birthplace_Elsewhere_P'],
        note='Born outside Australia / persons who stated their country of birth'),
    'pct_non_english_home': dict(
        label='Language other than English at home', type='share', basis='persons', unit='%',
        num=['G01:Lang_used_home_Oth_Lang_P'],
        den=['G01:Lang_used_home_Eng_only_P', 'G01:Lang_used_home_Oth_Lang_P'],
        note='Uses a language other than English at home / persons who stated the language used at home'),
    'pct_no_religion': dict(
        label='No religion or secular beliefs', type='share', basis='persons', unit='%',
        num=['G14:SB_OSB_NRA_Tot_P'],
        den=['G14:Tot_P', '-G14:Religious_affiliation_ns_P'],
        note='Secular beliefs, other spiritual beliefs or no religious affiliation / persons who stated a religious '
             'affiliation (or none)'),
    'pct_christian': dict(
        label='Christian', type='share', basis='persons', unit='%',
        num=['G14:Christianity_Tot_P'],
        den=['G14:Tot_P', '-G14:Religious_affiliation_ns_P'],
        note='Christianity (all denominations) / persons who stated a religious affiliation (or none)'),
    'pct_renting': dict(
        label='Renting', type='share', basis='dwellings', unit='%',
        num=['G37:R_Tot_Total'],
        den=['G37:Total_Total', '-G37:Ten_type_NS_Total'],
        note='Rented occupied private dwellings / occupied private dwellings that stated their tenure'),
    'pct_flat_apartment': dict(
        label='Flat or apartment', type='share', basis='dwellings', unit='%',
        num=['G37:Total_DS_Flat_apart'],
        den=['G37:Total_Total', '-G37:Total_DS_not_stated'],
        note='Flats or apartments / occupied private dwellings that stated their dwelling structure'),
    'pct_unemployed': dict(
        label='Unemployed', type='share', basis='persons', unit='%',
        num=['G43:lfs_Unmplyed_lookng_for_wrk_P'],
        den=['G43:lfs_Tot_LF_P'],
        note='Unemployed, looking for work / labour force'),
    'pct_indigenous': dict(
        label='Aboriginal and/or Torres Strait Islander', type='share', basis='persons', unit='%',
        num=['G01:Indigenous_P_Tot_P'],
        den=['G01:Tot_P_P'],
        note='Aboriginal and/or Torres Strait Islander persons / total persons'),
    'pct_university_attending': dict(
        label='Attending university', type='share', basis='persons', unit='%',
        num=['G15:Tert_Uni_other_high_edu_Tot_P'],
        den=['G01:Tot_P_P'],
        note='Attending university or other higher education / total persons'),
    'pct_aus_citizen': dict(
        label='Australian citizens', type='share', basis='persons', unit='%',
        num=['G01:Australian_citizen_P'],
        den=['G01:Tot_P_P'],
        note='Australian citizens / total persons'),
}


def log(msg):
    print(msg, flush=True)


def terms(spec):
    """['G01:A', '-G01:B'] -> [(+1, 'G01', 'A'), (-1, 'G01', 'B')]"""
    out = []
    for s in spec:
        sign = -1 if s.startswith('-') else 1
        table, col = s.lstrip('-').split(':')
        out.append((sign, table, col))
    return out


def read_datapack(raw_dir):
    """The DataPack tables the config needs, joined on SA1 code, as {(table, column): Series}."""
    needed = {}
    for v in VARIABLES.values():
        for _, t, c in terms(v['num']) + terms(v['den']):
            needed.setdefault(t, set()).add(c)
    cols, codes = {}, None
    for table, wanted in sorted(needed.items()):
        files = glob.glob(os.path.join(raw_dir, DATAPACK_GLOB.format(table=table)), recursive=True)
        assert len(files) == 1, f'{table}: expected one DataPack file, found {files}'
        df = pd.read_csv(files[0], dtype={'SA1_CODE_2021': str}).set_index('SA1_CODE_2021')
        missing = wanted - set(df.columns)
        assert not missing, f'{table}: columns not in the DataPack: {missing}'
        codes = df.index if codes is None else codes
        assert df.index.equals(codes), f'{table}: SA1 list differs from the other tables'
        for c in wanted:
            cols[(table, c)] = df[c]
    log(f'DataPack: {len(codes):,} SA1s; tables {", ".join(sorted(needed))}')
    return codes, cols


def build_sa1(codes, cols):
    out = pd.DataFrame(index=codes)
    for name, v in VARIABLES.items():
        total = lambda spec: sum(sign * cols[(t, c)].astype(float) for sign, t, c in terms(spec))
        if v['type'] == 'share':
            num, den = total(v['num']), total(v['den'])
            # ABS perturbation (small random changes to every cell) can leave a difference of two counts below 0
            # (e.g. 15+ minus G49), or a numerator above its denominator, in a tiny SA1. Count and fix those.
            fixes = []
            if (den < 0).any():
                fixes.append(f'denominator < 0 in {(den < 0).sum()}')
                den = den.clip(lower=0)
            if (num < 0).any():
                fixes.append(f'numerator < 0 in {(num < 0).sum()}')
                num = num.clip(lower=0)
            if (num > den).any():
                fixes.append(f'numerator > denominator in {(num > den).sum()}')
                num = num.where(num <= den, den)
            if fixes:
                log(f'  {name}: {"; ".join(fixes)} SA1s (ABS perturbation): clipped to 0 <= numerator <= denominator')
            out[f'{name}_num'], out[f'{name}_den'] = num.round().astype(int), den.round().astype(int)
        else:
            (sign, t, c), = terms(v['num'])
            med = cols[(t, c)].astype(float)
            out[name] = med.where(med > 0)   # ABS writes 0 where there's no median (no people, or no renters)
    out.index.name = 'SA1_CODE_2021'
    return out.reset_index()


def read_mb_counts(raw_dir):
    parts = []
    for sheet in MB_COUNTS_SHEETS:
        d = pd.read_excel(os.path.join(raw_dir, MB_COUNTS_XLSX), sheet_name=sheet, header=6,
                          dtype={'MB_CODE_2021': str})
        d = d[d.MB_CODE_2021.str.fullmatch(r'\d{11}', na=False)]   # drop the footnote rows
        parts.append(d)
    c = pd.concat(parts, ignore_index=True)
    assert (c.State == int(VIC_STATE_CODE)).all() and c.MB_CODE_2021.is_unique
    c = c.rename(columns={'Person': 'persons', 'Dwelling': 'dwellings'})
    c[['persons', 'dwellings']] = c[['persons', 'dwellings']].fillna(0).astype(int)
    log(f'Mesh block counts: {len(c):,} Victorian mesh blocks; {c.persons.sum():,} persons, {c.dwellings.sum():,} dwellings')
    return c[['MB_CODE_2021', 'persons', 'dwellings']]


def read_mb_points(raw_dir):
    mb = pyogrio.read_dataframe(os.path.join(raw_dir, MB_SHP), where=f"STE_CODE21='{VIC_STATE_CODE}'",
                                columns=['MB_CODE21', 'SA1_CODE21', 'MB_CAT21', 'STE_CODE21'])   # filter field must be read
    log(f'Mesh block boundaries: {len(mb):,} Victorian mesh blocks ({mb.geometry.isna().sum()} non-spatial)')
    pts = mb.geometry.to_crs(VICGRID).representative_point()   # always inside the polygon; None stays None
    out = pd.DataFrame({'MB_CODE_2021': mb.MB_CODE21, 'SA1_CODE_2021': mb.SA1_CODE21,
                        'x': pts.x.round(1), 'y': pts.y.round(1)})
    return out, mb


def main(argv=None):
    ap = argparse.ArgumentParser(description='Prepare 2021 Census SA1 and mesh block data for Step 10.')
    ap.add_argument('--raw-dir', default=os.path.join(HERE, 'raw'))
    ap.add_argument('--out-dir', default=os.path.join(HERE, 'data'))
    args = ap.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)

    codes, cols = read_datapack(args.raw_dir)
    sa1 = build_sa1(codes, cols)
    counts = read_mb_counts(args.raw_dir)
    pts, mb = read_mb_points(args.raw_dir)
    mbs = pts.merge(counts, on='MB_CODE_2021', how='outer', indicator=True)
    assert (mbs._merge == 'both').all(), mbs._merge.value_counts()
    mbs = mbs.drop(columns='_merge')[['MB_CODE_2021', 'SA1_CODE_2021', 'persons', 'dwellings', 'x', 'y']]
    mbs = mbs.sort_values('MB_CODE_2021').reset_index(drop=True)

    # --- Checks ---------------------------------------------------------------------------------------------------
    vic_total = counts.persons.sum()
    assert mbs.persons.sum() == vic_total
    no_mb = set(sa1.SA1_CODE_2021) - set(mbs.SA1_CODE_2021)
    assert not no_mb, f'{len(no_mb)} DataPack SA1s with no mesh block, e.g. {sorted(no_mb)[:5]}'
    for name, v in VARIABLES.items():
        if v['type'] == 'share':
            s = sa1[f'{name}_num'] / sa1[f'{name}_den'].where(sa1[f'{name}_den'] > 0)
            assert s.dropna().between(0, 1).all(), name
    sa1_persons = cols[('G01', 'Tot_P_P')].sum() if ('G01', 'Tot_P_P') in cols else None
    unplaced = mbs[mbs.x.isna()]
    log(f'Persons: mesh block counts {vic_total:,}; DataPack G01 total {sa1_persons:,}; '
        f'in non-spatial mesh blocks (no usual address, migratory, offshore, shipping): {unplaced.persons.sum():,}')
    sa1_shp = os.path.join(args.raw_dir, SA1_SHP)
    if os.path.exists(sa1_shp):   # optional: SA1 boundaries agree with the mesh blocks' SA1 codes
        sa1_b = pyogrio.read_dataframe(sa1_shp, where=f"STE_CODE21='{VIC_STATE_CODE}'", columns=['SA1_CODE21', 'STE_CODE21'],
                                       read_geometry=False)
        assert set(sa1_b.SA1_CODE21) == set(mbs.SA1_CODE_2021), 'SA1 boundary codes differ from the mesh blocks'
        log(f'SA1 boundaries: {len(sa1_b):,} Victorian SA1s, same codes as the mesh blocks')

    # --- Write ----------------------------------------------------------------------------------------------------
    sa1.to_csv(os.path.join(args.out_dir, OUT_SA1), index=False)
    mbs.to_csv(os.path.join(args.out_dir, OUT_MB), index=False)
    pd.DataFrame([{'variable': k, 'label': v['label'], 'type': v['type'], 'basis': v['basis'], 'unit': v['unit'],
                   'numerator': ' + '.join(v['num']).replace('+ -', '- '), 'denominator': ' + '.join(v['den']).replace('+ -', '- '),
                   'definition': v['note']} for k, v in VARIABLES.items()]
                 ).to_csv(os.path.join(args.out_dir, OUT_VARS), index=False)
    for f in (OUT_SA1, OUT_MB, OUT_VARS):
        p = os.path.join(args.out_dir, f)
        log(f'Wrote {p} ({os.path.getsize(p) / 1e6:.1f} MB)')
    # Victoria-wide shares, for a quick look
    log('Victoria: ' + '; '.join(f'{k} {sa1[k + "_num"].sum() / sa1[k + "_den"].sum():.1%}'
                                 for k, v in VARIABLES.items() if v['type'] == 'share'))


if __name__ == '__main__':
    sys.exit(main())
