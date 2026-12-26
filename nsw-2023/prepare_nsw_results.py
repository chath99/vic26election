#!/usr/bin/env python3
"""Turn the NSW 2023 booth results into the CSV layout the dashboard build reads (the same layout as the VIC ABC scrape),
so build_encrypted_dashboard.py --nsw-data-dir OUTDIR can add the NSW tabs.

Inputs:
  nsw2023-booths/data/nsw2023_fp_by_booth_long.csv    first preferences by booth (from Sondagio, after the NSWEC check count)
  nsw2023-booths/data/nsw2023_fp_district_totals.csv  exact district first preferences
  nsw-2023/booth_locations_2023.csv                    booth locations (locate_booths.py)
  https://www.abc.net.au/news/elections/nsw/2023/results  ABC electorate codes, final two-candidate-preferred votes and
                                                          the time the ABC last updated each district

Writes to OUTDIR (keep it out of git: it holds results):
  nsw2023_booth_results_long.csv  one row per located election-day booth per candidate: electorate_code, electorate,
                                  booth_id, booth, lat, lon, booth_total_votes, party, pct, est_votes
  nsw2023_booth_map_sources.csv   per district: counted_pct (100), in_doubt (False), abc_updated
  nsw2023_district_fp.csv         per district and party: exact first-preference votes (every vote type)
  nsw2023_tcp_summary.csv         per district: winner and runner-up with their final two-candidate-preferred votes
  nsw2023_unlocated_booths.csv    booths left off the maps because they have no location

Early voting centres are left out for now: only 29% have a location. Their votes, and those of unlocated booths and
postal/absent votes, still count in the district totals.

party: a party code (ALP, LIB, NAT, GRN, SFF, ONP, ...) or, for an independent, the candidate's surname (the build
groups those as IND). Usage: python3 nsw-2023/prepare_nsw_results.py OUTDIR
"""
import argparse
import json
import os
import re
import urllib.request

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', 'nsw2023-booths', 'data')
LOCATIONS = os.path.join(HERE, 'booth_locations_2023.csv')
RESULTS_URL = 'https://www.abc.net.au/news/elections/nsw/2023/results'
PARTY_CODES = {'Labor': 'ALP', 'Liberal': 'LIB', 'Nationals': 'NAT', 'Greens': 'GRN', 'Shooters': 'SFF',
               'One Nation': 'ONP', 'Animal Justice': 'AJP', 'Legalise Cannabis': 'LCN', 'Lib Dems': 'LDP',
               'Sustainable Aus': 'SAP', 'Public Education': 'PEP', 'IMOP': 'IMOP', 'Socialist Alliance': 'SAL',
               'Small Business': 'SBP',
               # full names, as in the district totals file
               'Shooters, Fishers and Farmers': 'SFF', 'Liberal Democrats': 'LDP', 'Sustainable Australia': 'SAP',
               'Informed Medical Options': 'IMOP'}
PREFIX = 'nsw2023_'


def party_code(label, candidate=None):
    if label == 'Independent':     # district totals file: the surname comes from the candidate's name
        return candidate.split()[-1]
    m = re.fullmatch(r'(.+) \(Ind\.\)', label)
    if m:
        return m.group(1)          # independent: surname (not all capitals, so the build labels it IND)
    assert label in PARTY_CODES, f'unknown party label {label!r}: add it to PARTY_CODES'
    return PARTY_CODES[label]


def abc_electorates():
    req = urllib.request.Request(RESULTS_URL, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=60) as r:
        page = r.read().decode('utf-8', 'replace')
    s = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S).group(1)
    i = s.find('"electorates":[')
    e, _ = json.JSONDecoder().raw_decode(s[i + len('"electorates":'):])
    assert len(e) == 93 and all(x['isFinalResult'] for x in e)
    return e


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('outdir')
    out_dir = ap.parse_args().outdir
    os.makedirs(out_dir, exist_ok=True)

    fp = pd.read_csv(os.path.join(SRC, 'nsw2023_fp_by_booth_long.csv'))
    totals = pd.read_csv(os.path.join(SRC, 'nsw2023_fp_district_totals.csv'))
    loc = pd.read_csv(LOCATIONS)
    elec = abc_electorates()
    code = {x['name']: x['code'] for x in elec}
    assert set(fp.district) == set(code) == set(totals.district)

    # --- Booth results: located election-day booths only -----------------------------------------------------------
    keys = ['district', 'booth_type', 'booth']
    fp = fp.merge(loc[keys + ['lat', 'lon']], on=keys, how='left', validate='many_to_one')
    day = fp[fp.booth_type == 'Election day']
    located = day[day.lat.notna()].copy()
    unlocated = fp[fp.lat.isna() | (fp.booth_type != 'Election day')].drop_duplicates(keys)[keys + ['booth_full_name']]
    booth_ids = located.drop_duplicates(keys)[keys].reset_index(drop=True)
    booth_ids['booth_id'] = [f'{code[d]}-{i + 1:03d}' for d, i in
                             zip(booth_ids.district, booth_ids.groupby('district').cumcount())]
    located = located.merge(booth_ids, on=keys)
    long = pd.DataFrame({
        'electorate_code': located.district.map(code), 'electorate': located.district, 'booth_id': located.booth_id,
        'booth': located.booth, 'lat': located.lat, 'lon': located.lon,
        'booth_total_votes': located.formal_votes, 'party': located.party.map(party_code),
        'pct': located.pct, 'est_votes': located.est_votes})
    long = long[long.pct.notna()]
    assert not long.duplicated(['booth_id', 'party']).any()
    long.to_csv(os.path.join(out_dir, PREFIX + 'booth_results_long.csv'), index=False)
    unlocated.to_csv(os.path.join(out_dir, PREFIX + 'unlocated_booths.csv'), index=False)

    # --- District status, totals and two-candidate-preferred result -------------------------------------------------
    pd.DataFrame({'electorate': [x['name'] for x in elec], 'counted_pct': 100.0, 'in_doubt': False,
                  'abc_updated': [x['updated'] for x in elec]}).to_csv(
        os.path.join(out_dir, PREFIX + 'booth_map_sources.csv'), index=False)
    pd.DataFrame({'electorate': totals.district, 'party': [party_code(p, c) for p, c in zip(totals.party, totals.candidate)],
                  'votes': totals.votes}).to_csv(
        os.path.join(out_dir, PREFIX + 'district_fp.csv'), index=False)
    tcp = []
    for x in elec:
        w, l = x['leadingCandidate'], x['trailingCandidate']
        tcp.append({'electorate': x['name'], 'winner': w['name'], 'winner_party': w['party']['code'],
                    'winner_votes': w['simple2CP']['votes'], 'runner_up': l['name'],
                    'runner_up_party': l['party']['code'], 'runner_up_votes': l['simple2CP']['votes']})
    tcp = pd.DataFrame(tcp)
    assert (tcp.winner_votes > tcp.runner_up_votes).all()
    tcp.to_csv(os.path.join(out_dir, PREFIX + 'tcp_summary.csv'), index=False)

    n_day = day.drop_duplicates(keys).shape[0]
    print(f'Wrote {out_dir}: {booth_ids.shape[0]:,} of {n_day:,} election-day booths located '
          f'({booth_ids.shape[0] / n_day:.1%}); {len(unlocated):,} booths/centres left off the maps; '
          f'seats: {tcp.winner_party.value_counts().to_dict()}')


if __name__ == '__main__':
    main()
