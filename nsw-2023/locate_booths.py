#!/usr/bin/env python3
"""Give each NSW 2023 polling place a location, until the NSWEC's own 2023 venue map can be read (the NSWEC site is
offline until 9am 4 Jan 2027). Two sources, tried in this order, and only inside the district (3 km buffer), so a
same-named venue elsewhere is never used:

  1. abc2019: the ABC's 2019 polling places (nsw-2023/booth_locations_abc2019.csv, from fetch_booth_locations.py),
     matched on the short booth name. These are the coordinates of the same-named 2019 venue.
  2. nsw_foi: Spatial Services NSW Features of Interest (building complexes, cultural points and education
     facilities, CC BY 4.0), matched on the booth's full venue name. The distinctive words of the name must match
     exactly ('exact'); or the feature's name may have one more word that isn't a venue type, such as 'West'
     ('approximate', a possible near neighbour).

Booths with no match have no location: prepare_nsw_results.py leaves them off the booth maps (their votes still count
in the district totals). The list of venues comes from nsw2023-booths/data/nsw2023_fp_by_booth_long.csv.

Writes nsw-2023/booth_locations_2023.csv: district, booth_type, booth, booth_full_name, lat, lon, location_source,
location_match (exact / approximate), matched_name. No results are written.

Usage: python3 nsw-2023/locate_booths.py
"""
import json
import os
import re
import urllib.request

import geopandas as gpd
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..')
BOOTHS_CSV = os.path.join(ROOT, 'nsw2023-booths', 'data', 'nsw2023_fp_by_booth_long.csv')
ABC2019_CSV = os.path.join(HERE, 'booth_locations_abc2019.csv')
DISTRICT_SHP = os.path.join(ROOT, 'NSW_SED_2021', 'NSW_SED_2021.shp')
OUT = os.path.join(HERE, 'booth_locations_2023.csv')
FOI_CACHE = os.path.join(HERE, 'raw', 'nsw_foi_points.json')   # git-ignored
NSW_LAMBERT = 'EPSG:8058'
DISTRICT_BUFFER_M = 3000
SAME_PLACE_M = 300   # several features with the same name count as one place if they're this close
FOI = 'https://portal.spatial.nsw.gov.au/server/rest/services/'
FOI_LAYERS = [('NSW_Features_of_Interest_Category', 3), ('NSW_Features_of_Interest_Category', 2)] + \
             [('NSW_FOI_Education_Facilities', i) for i in range(6)]
# Words that don't identify a venue (dropped before comparing names)
GENERIC = {'community', 'centre', 'center', 'hall', 'the', 'and', 'of', 'room', 'rooms', 'meeting', 'building',
           'function', 'cntr', 'comm', 'ctr', 'inc', 'ltd', 'level', 'ground', 'floor', 'main', 'complex',
           'auditorium', 'school', 'church', 'memorial', 'evc'}
# Venue-type words: an extra one in the feature's name means a different venue (e.g. 'High' school v. the hall)
TYPE_WORDS = {'high', 'public', 'primary', 'college', 'school', 'church', 'anglican', 'catholic', 'uniting',
              'baptist', 'presbyterian', 'rsl', 'club', 'aquatic', 'library', 'hospital', 'preschool', 'tafe',
              'university', 'campus', 'oval', 'park', 'station', 'office', 'pool', 'stadium', 'museum'}


def words(s):
    s = re.sub(r"['\u2019]", '', str(s).lower())
    s = re.sub(r'\bst\b', 'saint', s)
    return [t for t in re.sub(r'[^a-z0-9 ]', ' ', s).split() if t]


def key(s):
    return frozenset(t for t in words(s) if t not in GENERIC)


def short_key(s):
    return re.sub(r'[^a-z0-9]', '', str(s).lower())


def foi_points():
    if os.path.exists(FOI_CACHE):
        with open(FOI_CACHE) as f:
            return json.load(f)
    out = []
    for svc, lyr in FOI_LAYERS:
        off = 0
        while True:
            url = (f'{FOI}{svc}/FeatureServer/{lyr}/query?where=generalname+IS+NOT+NULL&outFields=generalname'
                   f'&outSR=4326&resultOffset={off}&resultRecordCount=2000&f=json')
            with urllib.request.urlopen(url, timeout=120) as r:
                feats = json.load(r)['features']
            if not feats:
                break
            out += [{'name': f['attributes']['generalname'], 'lon': f['geometry']['x'], 'lat': f['geometry']['y']}
                    for f in feats]
            off += len(feats)
        print(f'{svc}/{lyr}: {len(out):,} named points so far', flush=True)
    os.makedirs(os.path.dirname(FOI_CACHE), exist_ok=True)
    with open(FOI_CACHE, 'w') as f:
        json.dump(out, f)
    return out


def main():
    fp = pd.read_csv(BOOTHS_CSV)
    booths = (fp.drop_duplicates(['district', 'booth_type', 'booth'])
              [['district', 'booth_type', 'booth', 'booth_full_name']].reset_index(drop=True))
    districts = gpd.read_file(DISTRICT_SHP).set_index('DISTRICT').geometry
    assert set(booths.district.str.upper()) <= set(districts.index)

    abc = pd.read_csv(ABC2019_CSV)
    abc['k'] = abc.polling_place.map(short_key)
    abc = gpd.GeoDataFrame(abc, geometry=gpd.points_from_xy(abc.lon, abc.lat), crs='EPSG:4326').to_crs(NSW_LAMBERT)
    foi = pd.DataFrame(foi_points())
    foi = gpd.GeoDataFrame(foi, geometry=gpd.points_from_xy(foi.lon, foi.lat), crs='EPSG:4326').to_crs(NSW_LAMBERT)
    foi['key'] = foi.name.map(key)

    rows = []
    for b in booths.itertuples():
        area = districts[b.district.upper()].buffer(DISTRICT_BUFFER_M)
        hit = abc[(abc.k == short_key(b.booth)) & abc.intersects(area)].drop_duplicates(['lat', 'lon'])
        if len(hit) == 1:
            rows.append(('abc2019', 'exact', hit.polling_place.iloc[0], hit.lat.iloc[0], hit.lon.iloc[0]))
            continue
        bk = key(b.booth_full_name)
        cand = foi[foi.intersects(area)]
        found = None
        if bk:
            for match, test in (('exact', lambda x: x == bk),
                                ('approximate', lambda x: len(bk) >= 2 and bk < x and len(x - bk) == 1
                                 and not (x - bk) & TYPE_WORDS)):
                hit = cand[cand.key.map(test)]
                if len(hit) and hit.geometry.distance(hit.geometry.iloc[0]).max() <= SAME_PLACE_M:
                    found = ('nsw_foi', match, hit.name.iloc[0], hit.lat.iloc[0], hit.lon.iloc[0])
                    break
        rows.append(found or (None, None, None, None, None))
    loc = pd.DataFrame(rows, columns=['location_source', 'location_match', 'matched_name', 'lat', 'lon'])
    out = pd.concat([booths, loc], axis=1)[['district', 'booth_type', 'booth', 'booth_full_name', 'lat', 'lon',
                                            'location_source', 'location_match', 'matched_name']]
    out['lat'], out['lon'] = out.lat.round(6), out.lon.round(6)
    out.to_csv(OUT, index=False)
    print(f'Wrote {OUT}')
    print(pd.crosstab(out.booth_type, out.location_source.fillna('no location') + ' ' + out.location_match.fillna(''),
                      margins=True))


if __name__ == '__main__':
    main()
