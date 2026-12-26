# NSW 2023 state election: dashboard inputs

The dashboard's **NSW 2023** view (the NSW button on the left of the dashboard) is built from the booth results in
`nsw2023-booths/` plus the files here. It is a stopgap until the NSW Electoral Commission (NSWEC) and ABS sites are back
online (both are down for the holidays until 9am 4 Jan 2027).

## What the NSW view has now

| Tab | Status |
| --- | --- |
| Leading party by booth | Election-day booths with a location (2,439 of 2,620, 93%) |
| Party primary vote share | Same booths; drop-down: ALP, LIB, NAT, GRN, SFF, IND, Other |
| Early vote centres | Not yet: only 107 of 371 centres have a location. The tab shows a note |
| Districts | All 93, shaded by the leader on exact district first preferences (every vote type) |
| Preference distribution | Winner and final two-candidate-preferred votes per district (ABC final results). No transfers or exhausted ballots yet |
| Demographics by catchment | Not yet: needs NSW Census data (ABS). The tab shows a note |

## Files

| Path | What it is |
| --- | --- |
| `fetch_boundaries.py` | Downloads the 93 district boundaries (2021 redistribution) from Spatial Services NSW into `NSW_SED_2021/` |
| `fetch_booth_locations.py` | Writes `booth_locations_abc2019.csv`: 2019 polling place names and coordinates from the ABC's 2023 guide (no results) |
| `locate_booths.py` | Writes `booth_locations_2023.csv`: a location for each 2023 booth, or none (see below) |
| `prepare_nsw_results.py` | Turns the booth results into the CSVs the build reads, in a folder you name (git-ignored: it holds results). The refresh workflow runs it each time |
| `booth_locations_abc2019.csv`, `booth_locations_2023.csv` | Venue coordinates (committed: no results) |

## Booth locations

`locate_booths.py` tries, in order, and only within 3 km of the booth's own district:

1. the same-named 2019 polling place in the ABC's 2023 guide (2,270 booths)
2. a building, school or hall in Spatial Services NSW's Features of Interest data, matched on the full venue name
   (169 booths and 107 early voting centres). The distinctive words must match exactly, or the feature may have one
   extra word that isn't a venue type; those 21 are marked `approximate` in `location_match`.

Booths with no match are left off the booth maps; their votes still count in the district totals. Once the NSWEC's
2023 venue map is readable, use it instead.

## After 4 Jan 2027

- Booth and early voting centre locations from the NSWEC venue map (`map.elections.nsw.gov.au`, needs allowing in the
  cloud environment) for the remaining booths and the early vote centres tab.
- The NSWEC distribution of preferences, continued to the final two with an Exhausted column, for the preference tab
  (the build already handles exhausted ballots when the DOP files are in the NSW data folder).
- NSW Census 2021 (ABS DataPack and mesh blocks) via `census-analysis/prepare_census.py`, written as
  `sa1_census_2021_nsw.csv` and `mb_2021_nsw.csv`, for the demographics tab.

## Sources and licences

- Boundaries and Features of Interest: Spatial Services NSW (DCS), CC BY 4.0.
- 2019 polling place coordinates and final two-candidate-preferred votes: ABC NSW 2023 election guide and results.
- Booth results: see `nsw2023-booths/README.md`.
