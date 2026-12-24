# Census 2021 demographics by polling-booth catchment

Data for the dashboard's **Demographics by catchment** tab (Step 10 of `build_encrypted_dashboard.py`). It gives each election-day booth a catchment and attaches 2021 Census figures to it. The build writes one table of booths x demographics, `booth_demographics_2021.csv`, which joins to the ABC results on `electorate_code` + `booth_id`.

`correlate_primaries.py` joins that table to the booth results and draws correlation charts (see [Correlation charts](#correlation-charts)). `regress_primaries.py` runs a within-district regression on the same join (see [Regression](#regression)). Nothing else here joins election results.

## Files

| Path | What it is |
| --- | --- |
| `prepare_census.py` | One-off script: reads the raw ABS files and writes the three CSVs below. The variable list (`VARIABLES`) is at the top |
| `data/sa1_census_2021_vic.csv` | One row per Victorian SA1: `SA1_CODE_2021`, each share's `_num` and `_den` counts, and the SA1 medians |
| `data/mb_2021_vic.csv` | One row per Victorian mesh block: `MB_CODE_2021`, `SA1_CODE_2021`, `persons`, `dwellings`, and `x`, `y`: a point inside the mesh block (`representative_point`) in EPSG:7899 (GDA2020 Vicgrid, metres). Blank for the 3 non-spatial mesh blocks (no usual address, migratory, offshore). No polygons are kept |
| `data/census_variables.csv` | The variable list (label, type, basis, unit, numerator, denominator, definition), written from `VARIABLES`. The build reads it, so a new variable needs no change to the build |
| `raw/` | The ABS downloads (git-ignored) |
| `correlate_primaries.py` | Correlation charts and tables: Census variables v. Greens, Labor, Liberal and One Nation primary votes by booth |
| `regress_primaries.py` | Within-district regression of booth primary vote on seven Census variables, with robustness checks |
| `output/` | What `correlate_primaries.py` and `regress_primaries.py` write (git-ignored: it holds election results) |

## Sources and licence

Australian Bureau of Statistics, 2021 Census of Population and Housing, and the Australian Statistical Geography Standard (ASGS) Edition 3. © Commonwealth of Australia (ABS), used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The figures here are derived from ABS data: the catchment allocation is ours, not the ABS's.

Download these into `raw/` and unzip each into the folder shown:

| File | URL | Unzip to |
| --- | --- | --- |
| 2021 Census General Community Profile DataPack, SA1, Victoria (short headers) | https://www.abs.gov.au/census/find-census-data/datapacks/download/2021_GCP_SA1_for_VIC_short-header.zip | `raw/gcp/` |
| Mesh blocks 2021, ASGS Ed 3, GDA2020 shapefile (Australia; there is no Victoria-only file) | https://www.abs.gov.au/statistics/standards/australian-statistical-geography-standard-asgs-edition-3/jul2021-jun2026/access-and-downloads/digital-boundary-files/MB_2021_AUST_SHP_GDA2020.zip | `raw/mb/` |
| Mesh Block Counts, 2021 (usual residents and dwellings) | https://www.abs.gov.au/census/guide-census-data/mesh-block-counts/2021/Mesh%20Block%20Counts%2C%202021.xlsx | `raw/` (no unzip; sheets `Table 2` and `Table 2.1` are Victoria) |
| Optional, checks only: SA1 2021, GDA2020 shapefile | https://www.abs.gov.au/statistics/standards/australian-statistical-geography-standard-asgs-edition-3/jul2021-jun2026/access-and-downloads/digital-boundary-files/SA1_2021_AUST_SHP_GDA2020.zip | `raw/sa1/` |

## Variables

Every share keeps its numerator and denominator counts. Columns are named as in the DataPack (`Metadata/Metadata_2021_GCP_DataPack_R1_R2.xlsx`); `A - B` means total A minus not-stated B.

| Variable | Numerator | Denominator | Split by |
| --- | --- | --- | --- |
| `pct_bachelor_plus` | G43 postgraduate + graduate diploma/certificate + bachelor degree | G43 persons aged 15+ | persons |
| `pct_no_post_school` | G43 persons 15+ minus G49B total with a non-school qualification | G43 persons aged 15+ | persons |
| `pct_blue_collar` | G60B technicians and trades + machinery operators and drivers + labourers | G60B employed persons (total) | persons |
| `pct_professional_manager` | G60B professionals + managers | G60B employed persons (total) | persons |
| `median_age` | G02 median age (SA1) | (median) | persons |
| `median_hh_income_weekly` | G02 median total household income, weekly (SA1) | (median) | persons |
| `median_rent_weekly` | G02 median weekly rent (SA1) | (median) | persons |
| `pct_age_18_34` | G04A single years 18, 19, and groups 20-24, 25-29, 30-34 | G04B total persons | persons |
| `pct_age_65_plus` | G01 aged 65-74 + 75-84 + 85+ | G01 total persons | persons |
| `pct_born_overseas` | G01 born elsewhere | G01 born in Australia + born elsewhere (stated) | persons |
| `pct_non_english_home` | G01 other language at home | G01 English only + other language (stated) | persons |
| `pct_no_religion` | G14 secular beliefs, other spiritual beliefs and no religious affiliation (total) | G14 total - religious affiliation not stated | persons |
| `pct_christian` | G14 Christianity total | G14 total - religious affiliation not stated | persons |
| `pct_renting` | G37 rented, total | G37 occupied private dwellings - tenure not stated | dwellings |
| `pct_flat_apartment` | G37 flat or apartment, total | G37 occupied private dwellings - dwelling structure not stated | dwellings |
| `pct_unemployed` | G43 unemployed, looking for work | G43 labour force | persons |
| `pct_indigenous` | G01 Aboriginal and/or Torres Strait Islander persons | G01 total persons | persons |
| `pct_university_attending` | G15 attending university or other higher education | G01 total persons | persons |
| `pct_aus_citizen` | G01 Australian citizens | G01 total persons | persons |

To add a variable, add an entry to `VARIABLES` in `prepare_census.py` and re-run it. The build and the dashboard drop-down pick it up from `census_variables.csv`.

## Method

1. **Booths** (in the build): election-day booths only, from the ABC scrape. EVCs are left out, and so are booths with fewer than 200 formal votes (`DEMOG_MIN_VOTES`). There is one point per `(electorate_code, booth_id)`, so a joint booth serving several districts is used separately in each one.
2. **Catchments**: for each district, a Voronoi diagram of that district's booths only, clipped to the district boundary (`STATE_ASSEMBLY_2022`). A district with one booth is a single catchment. Booths at the same spot in a district share one catchment. A booth outside the district it serves (64 in the test build) is moved to the nearest point just inside the district, for the Voronoi only. The build checks that each district's catchments cover it with no overlaps.
3. **Allocation**: each mesh block goes to the catchment that contains its point (a few coastal points outside every district go to the nearest catchment). Each SA1's counts are split across catchments in proportion to its mesh block persons in each catchment, or dwellings for the dwelling-based variables. An SA1 whose mesh blocks have no persons (or no dwellings) falls back to the other count, then to an equal split. Numerators and denominators are then added up per catchment and divided.
4. **Medians** can't be added up. A catchment's median is the person-weighted mean of its SA1 medians, so it is labelled "approx.". SA1s without a median (the ABS writes 0) are left out of that mean.
5. Catchments with fewer than 100 residents (`DEMOG_MIN_PERSONS`) show as missing, not 0.

`prepare_census.py` checks that the mesh block persons add up to the Victorian total in the counts file, that every DataPack SA1 has at least one mesh block (and the same SA1 codes as the SA1 boundaries), and that every share is between 0 and 1. The build checks that the allocated persons are within 0.5% of the Victorian total. Only the 9,110 people in non-spatial mesh blocks (no usual address and similar) can't be placed, so about 99.86% are allocated.

## Caveats

* The Census is from August 2021. Growth areas on the urban fringe have changed a lot since then.
* Voronoi catchments are an approximation. People don't always vote at their nearest booth, and many voted early, by post or at another district's booth.
* Only election-day booths are used. Early vote centres have no catchment.
* The ABS randomly adjusts small cells to protect privacy, so small SA1s can be inconsistent. A few dozen SA1s had a numerator above its denominator, or a difference below 0. The prep script clips those to 0 <= numerator <= denominator and logs how many.
* `pct_no_post_school` also counts people who didn't say whether they have a qualification, so it runs a little high.
* Medians are approximate (see Method).
* Catchments follow the 2022 district boundaries, which are reused for 2026.

## Re-running

```sh
pip install -r requirements.txt openpyxl pyogrio
# download and unzip the raw files into census-analysis/raw/ (see Sources)
python3 census-analysis/prepare_census.py
```

This takes about 15 seconds. It overwrites the three CSVs in `data/`. Commit them; the refresh workflow rebuilds the dashboard when they change.

## Correlation charts

`correlate_primaries.py` compares every variable with the Greens, Labor, Liberal and One Nation primary votes at election-day booths. It needs `matplotlib` and `scipy`, which the dashboard build doesn't:

```sh
pip install matplotlib scipy
python3 census-analysis/correlate_primaries.py <scrape folder>
```

The scrape folder needs `vic2026_booth_results_long.csv` and `booth_demographics_2021.csv`. The build writes the second one there, or pass it with `--demog`. Each refresh run's workflow artifact holds both. Outputs go to `census-analysis/output/` (change with `--out`):

| File | What it shows |
| --- | --- |
| `1_heatmap.png` | Pearson r for every variable x party: across all booths, and within districts (district averages removed, which strips out candidate and incumbency effects) |
| `2_profiles.png` | Each party's primary vote across fifths of six key variables, weighted by formal votes |
| `3_scatter.png` | Each party's two strongest relationships, booth by booth, with the average of each twentieth of booths |
| `correlations.csv` | Statewide Pearson, within-district Pearson and statewide Spearman for every variable x party |
| `booth_demog_primaries.csv` | The joined booth table behind all of the above |

A party is left out in districts where it didn't run (from `vec-preferences/data/vic2026_dop_counts.csv`). It is also left out at the few booths where it was outside the ABC's top five. These are correlations between areas, not people, and many variables move together (education, occupation, income and rent), so they can't say which one is doing the work. Election-day booths are only about 35% of the vote.

## Regression

`regress_primaries.py` fits one weighted least squares model per party group (Greens, Labor, Coalition, One Nation, Others) of booth primary vote on seven standardised Census variables (bachelor degree+, log household income, aged 65+, non-English at home, renting, no religion, unemployed), with district fixed effects and district-clustered errors. It then runs the robustness checks: predictor swaps and VIFs, squared terms, a fractional multinomial logit, Moran's I and Conley spatial errors, drop-one-district, metro v. regional, out-of-sample prediction by district, weighting, vote cutoff, growth areas and missing-share bounds. The script's docstring describes each one.

```sh
pip install matplotlib scipy statsmodels
python3 census-analysis/regress_primaries.py <scrape folder>
```

It takes about 90 seconds (most of it is 200 bootstrap draws of the logit; `--boot` changes that). Tables, `results.json` and charts 1 to 6 go to `census-analysis/output/regression/` (change with `--out`), which is git-ignored.
