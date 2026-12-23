# build_encrypted_dashboard.py

Builds the password-protected **2026 Victorian state election polling booth dashboard** (`index.html`, for GitHub Pages) from an ABC booth-results scrape. It's a standalone version of the `2026 polling booth analysis` notebook: it runs the same steps (Steps 5-8 maps and both export cells), but you don't need to open or run the notebook.

## What it produces

| File | Default location | Publish? |
| --- | --- | --- |
| `index.html`: the encrypted unlock page (about 2.7 MB) | project folder | Yes, upload this one to GitHub Pages |
| `2026 polling booth maps.html`: the unencrypted dashboard (about 21 MB) | project folder, only written with `--save-plain` | No |

The dashboard has 5 tabs, each holding an interactive Leaflet (folium) map:

1. **Leading party by booth**: Voronoi (nearest-booth) areas around election-day booth locations, shaded by the leading party. Hover an area to see the booth's results bar chart.
2. **Party primary vote share**: the same areas shaded by one party's share (ALP, LIB, GRN, NAT, ONP or Other), picked from a drop-down.
3. **Early vote centres**: Voronoi areas around EVC sites, shaded by the site-total leader. Click an area to show the districts it counted for.
4. **Districts**: the 88 Assembly districts shaded by leader (booth and EVC votes added up). Click a district to see its booths and EVCs, then click a point to see its Voronoi area.
5. **Preference distribution**: the 88 districts shaded by the party that wins after preferences, from the VEC's final distribution of preferences (`vec-preferences/`). Hover a district to see the final two, the margin, and a heat map of where each excluded candidate's ballot papers went: rows are the excluded candidates in exclusion order, columns are the candidates they went to, and each cell is the % of that transfer, darker for a bigger share. The bottom two rows are the runner-up and the winner, each at 100% in their own column and labelled with their first preference votes.

The header note (ABC update time and the counted % range) comes from the data, not from typed-in values.

## How it works

1. **Inputs** (all paths default to the folder the script is in):
   * `<data folder>/vic2026_booth_results_long.csv`: booth results (each booth's top 5 plus `Others`, as %, plus booth totals and lat/lon), from `abc-scraper/vic2026_booth_scraper.py`.
   * `<data folder>/vic2026_booth_map_sources.csv`: count status per electorate (`counted_pct`, `in_doubt`, `abc_updated`).
   * `STATE_ASSEMBLY_2022/STATE_ASSEMBLY_2022.shp`: the 2022 district boundaries, which are reused for 2026.
   * `vec-preferences/data/vic2026_dop_*.csv`: the VEC distributions of preferences (see `vec-preferences/README.md`), for the preference distribution tab. Override with `--dop-dir`.
   * If you don't pass `--data-dir`, the data folder is the **newest** `yymmdd-hhmm` folder (for example `261203-0923`) that holds the results CSV.
2. **Prep** (same logic and same checks as the notebook):
   * EVCs are excluded from the Step 5/6 booth maps unless you pass `--include-evc`.
   * Joint booths are collapsed to one point per location.
   * Independents are grouped as `IND`.
   * Votes are estimated as ABC % x booth total.
   * Ties go to the party the ABC lists first.
   * The ABC `Others` group can't lead.
   * Voronoi cells are clipped to the Victoria outline.
   * The `assert` checks stop the run if the data looks wrong (for example, shares don't add to 100%, cells don't cover the state, or fewer than 88 districts).
   * Preference run-off (Step 9): for each district the script runs the count itself, excluding the lowest candidate each round and handing their ballot papers on as the VEC distributed them, until two remain. It stops the run unless the VEC excluded that same candidate at every count, every running total matches the VEC's, and the winner and winning party match the VEC's declared member.
3. **Dashboard page**: each map is rendered as a full folium page inside an iframe (`srcdoc`), one tab per map.
4. **Encryption**: the page is gzip-compressed, then encrypted with **AES-256-GCM**. The key is derived from the password with **PBKDF2-SHA256** (600,000 rounds, random 16-byte salt, random 12-byte IV). The saved `index.html` holds only base64 ciphertext and an unlock form. The browser decrypts it with Web Crypto and `DecompressionStream`, so it must be served over https, which GitHub Pages does.
5. **Checks before saving**:
   * The file is decrypted again in Python with the real password, and the result must match the dashboard exactly.
   * No readable dashboard content may remain in the locked file.

## Password

The script reads `DASHBOARD_PASSWORD`, in this order:

1. the `DASHBOARD_PASSWORD` environment variable, if it's set
2. a line `DASHBOARD_PASSWORD=...` in `variables.env` in the project folder (or the file given by `--env-file`)

The password must be at least 15 characters (5-6 random words is a good choice). Anyone can download `index.html` and try passwords offline, so a strong password is the only protection. The script never prints or saves the password. Anyone the project folder is shared with can read `variables.env`.

If the password is missing or too short, the script stops before the slow build step.

## Requirements

* Python 3.10+
* `pandas`, `geopandas`, `shapely >= 2.1` (for `coverage_simplify`), `folium`, `branca`, `jinja2`, `cryptography`

On Databricks serverless, `cryptography`, `pandas` and `jinja2` are already installed. Run `pip install folium geopandas` first.

## How to run

### On GitHub (automatic)

The **Refresh dashboard** workflow in `.github/workflows/refresh-dashboard.yml` scrapes, builds and commits `index.html` every 2 hours. It reads the password from the `DASHBOARD_PASSWORD` Actions secret. See the README for setup.

### On Databricks (web terminal, or a `%sh` cell in any notebook on serverless)

```sh
pip install folium geopandas --quiet
cd "/Workspace/Users/chathura.perera@melbourne.vic.gov.au/MISC20261201 - VIC election analysis"
python3 build_encrypted_dashboard.py
```

This takes about 40 seconds on serverless.

### Typical refresh

```sh
# 1. new scrape (folder named by Melbourne time)
OUT=$(TZ=Australia/Melbourne date +%y%m%d-%H%M)
python3 abc-scraper/vic2026_booth_scraper.py "$OUT" --prev 261203-0923/vic2026_booth_results_long.csv
# 2. rebuild the encrypted dashboard from the newest folder
python3 build_encrypted_dashboard.py
# 3. upload index.html to GitHub Pages
```

### Locally

Copy the script, a data folder, `STATE_ASSEMBLY_2022/` and `variables.env` (or set the environment variable) into one folder, then run:

```sh
pip install pandas geopandas shapely folium cryptography
python3 build_encrypted_dashboard.py --data-dir 261203-0923
```

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--project-dir PATH` | folder of the script | Base folder for all default paths |
| `--data-dir DIR` | newest `yymmdd-hhmm` folder | Scrape folder (absolute, or relative to the project folder) |
| `--district-shp PATH` | `STATE_ASSEMBLY_2022/STATE_ASSEMBLY_2022.shp` | District boundaries |
| `--env-file PATH` | `variables.env` | File holding `DASHBOARD_PASSWORD=` |
| `--out PATH` | `index.html` | Encrypted output |
| `--save-plain [PATH]` | off (path defaults to `2026 polling booth maps.html`) | Also save the unencrypted dashboard. Don't publish it |
| `--include-evc` | off | Add EVCs to the Step 5/6 booth maps |

## Output log

The script prints a short summary you can check after each refresh:

* the data folder used
* the number of electorates in doubt and the counted % range
* the ABC update time
* booths not yet reported
* leaders by booth location (Step 5), by EVC site (Step 7) and by district (Step 8)
* seats won after preferences, all checked against the VEC (Step 9)
* the dashboard size and the encrypted file size

## Keeping it in sync with the notebook

The script copies the notebook's logic as of 7 Dec 2026, so a change to the maps in the notebook is **not** picked up here automatically. If you change the notebook, make the same change in the script (or ask Genie Code to re-sync it). Running the script on the same data folder should print the same leader counts as the notebook's prep cells.
