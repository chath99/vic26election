#!/usr/bin/env python3
"""Download the NSW state electoral district boundaries (2021 redistribution, used at the 2023 election) and save them
as NSW_SED_2021/NSW_SED_2021.shp in GDA2020 NSW Lambert (EPSG:8058), the CRS the dashboard build uses for NSW.

Source: Spatial Services NSW, NSW Administrative Boundaries Theme, layer 4 (StateElectoralDistrict), CC BY 4.0.
https://portal.spatial.nsw.gov.au/server/rest/services/NSW_Administrative_Boundaries_Theme/FeatureServer/4

The layer holds the current boundaries. These are the 2021 redistribution's until the next NSW redistribution
(after the 2027 election), so check the count (93) and the names if you re-run this later.

Usage: python3 nsw-2023/fetch_boundaries.py
"""
import json
import os
import urllib.request

import geopandas as gpd
import shapely

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'NSW_SED_2021', 'NSW_SED_2021.shp')
URL = ('https://portal.spatial.nsw.gov.au/server/rest/services/NSW_Administrative_Boundaries_Theme/FeatureServer/4/query'
       '?where=1%3D1&outFields=districtname&outSR=4326&f=geojson')
NSW_LAMBERT = 'EPSG:8058'   # GDA2020 NSW Lambert (metres)
SIMPLIFY_M = 5              # simplified as one coverage, so shared borders stay shared


def main():
    with urllib.request.urlopen(urllib.request.Request(URL, headers={'User-Agent': 'Mozilla/5.0'}), timeout=300) as r:
        gj = json.load(r)
    g = gpd.GeoDataFrame.from_features(gj['features'], crs='EPSG:4326').to_crs(NSW_LAMBERT)
    g = g.rename(columns={'districtname': 'DISTRICT'})[['DISTRICT', 'geometry']].sort_values('DISTRICT').reset_index(drop=True)
    assert len(g) == 93 and g.DISTRICT.is_unique, f'{len(g)} districts'
    g['geometry'] = shapely.coverage_simplify(g.geometry.values, SIMPLIFY_M)
    assert g.is_valid.all()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    g.to_file(OUT)
    print(f'Wrote {OUT}: {len(g)} districts')


if __name__ == '__main__':
    main()
