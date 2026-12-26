#!/usr/bin/env python3
"""Polling place coordinates for NSW, from the ABC's 2023 NSW election guide (a stopgap until the NSWEC venue map for
2023 can be read: the NSWEC site is offline until 9am 4 Jan 2027).

Each district's guide page (https://www.abc.net.au/news/elections/nsw/2023/guide/<code>) embeds a map of the 2019
polling places, redistributed to the 2023 districts, from a CSV under /dat/news/elections/nsw/2023/guide/csv/. Only
the district, polling place name and coordinates are kept (no results). prepare_nsw_results.py matches 2023 booths to
these by name, so a 2023 booth at a venue not used in 2019 gets no location.

Writes nsw-2023/booth_locations_abc2019.csv: district, polling_place, lat, lon.
Needs network access to www.abc.net.au. Standard Python only.

Usage: python3 nsw-2023/fetch_booth_locations.py
"""
import csv
import io
import json
import os
import re
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'booth_locations_abc2019.csv')
RESULTS_URL = 'https://www.abc.net.au/news/elections/nsw/2023/results'
GUIDE_URL = 'https://www.abc.net.au/news/elections/nsw/2023/guide/{code}'
UA = {'User-Agent': 'Mozilla/5.0'}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read().decode('utf-8', 'replace')


def electorates():
    s = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', get(RESULTS_URL), re.S).group(1)
    i = s.find('"electorates":[')
    e, _ = json.JSONDecoder().raw_decode(s[i + len('"electorates":'):])
    return [(x['code'], x['name']) for x in e]


def main():
    rows = []
    for code, name in electorates():
        page = get(GUIDE_URL.format(code=code.lower()))
        paths = list(dict.fromkeys(re.findall(r'csv=(/dat/news/elections/nsw/2023/guide/csv/[^&"\\]+)', page)))
        assert paths, f'{name}: no polling place map found'
        for p in paths:
            for r in csv.DictReader(io.StringIO(get('https://www.abc.net.au' + p))):
                if r.get('Latitude') and r.get('Longitude'):
                    rows.append({'district': name, 'polling_place': r['PollingPlaceName'].strip(),
                                 'lat': float(r['Latitude']), 'lon': float(r['Longitude'])})
    seen, out = set(), []
    for r in rows:
        k = (r['district'], r['polling_place'])
        if k not in seen:
            seen.add(k)
            out.append(r)
    assert len({r['district'] for r in out}) == 93
    with open(OUT, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['district', 'polling_place', 'lat', 'lon'])
        w.writeheader()
        w.writerows(sorted(out, key=lambda r: (r['district'], r['polling_place'])))
    print(f'Wrote {OUT}: {len(out)} polling places in 93 districts')


if __name__ == '__main__':
    main()
