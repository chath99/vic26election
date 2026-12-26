# vic26election

Password-protected dashboard of state election results by polling booth, served with GitHub Pages from `index.html`: the 2026 Victorian election and the 2023 NSW election. Buttons on the left switch state; each state has the same six tabs on top.

## How it updates

The **Refresh dashboard** workflow (`.github/workflows/refresh-dashboard.yml`) runs every 2 hours, and on demand from the Actions tab. Each run:

1. scrapes booth results for all 88 seats from the ABC's "Polling place results" maps (`abc-scraper/vic2026_booth_scraper.py`)
2. stops there if none of the ABC data, the VEC preference data, the Census data and the build script has changed since the last build (compared using `.data-hash`)
3. prepares the NSW 2023 data (`nsw-2023/prepare_nsw_results.py`, into the runner's temp folder; if that fails the dashboard is built without NSW)
4. builds the encrypted dashboard (`build_encrypted_dashboard.py`) into `index.html`
5. commits `index.html` and `.data-hash` to `main`, which redeploys GitHub Pages

Scheduled refreshes end after **31 Dec 2026** (Melbourne time). The first scheduled run after that date disables the workflow, so it stops running. Until the workflow is disabled, runs you start by hand still refresh the dashboard after 31 Dec. To keep it going longer, change `END_DATE` near the top of the workflow file, and re-enable the workflow on the Actions tab if it has already been disabled.

The run fails without committing anything if any seat can't be scraped, or if the build script's data checks fail. The site then keeps showing the last good version.

Each run's scraped CSVs are kept for 30 days as a downloadable artifact on the workflow run, named `scrape-yymmdd-hhmm` in Melbourne time. They aren't committed, because this repo is public and the dashboard is password-protected.

The **Preference distribution** tab uses the VEC's final distribution of preferences, saved in `vec-preferences/` (see its README). These are the declared results, so they aren't re-scraped on each run. Re-run the scraper there and commit the CSVs if the VEC ever revises them.

The **Demographics by catchment** tab uses 2021 Census data prepared once by `census-analysis/prepare_census.py` (see its README). Each build also writes `booth_demographics_2021.csv` (booths x demographics) into the scrape folder, so it is in the workflow artifact. It joins to `vic2026_booth_results_long.csv` on `electorate_code` + `booth_id`.

### Run it now

Go to Actions, then **Refresh dashboard**, then **Run workflow**. Tick **force** to rebuild even if the data hasn't changed.

### Setup

- **`DASHBOARD_PASSWORD`**: an Actions secret (Settings, then Secrets and variables, then Actions). It's the password viewers type to open the dashboard, and it must be at least 15 characters. Changing the secret changes the password from the next build.
- **Workflow permissions**: Settings, then Actions, then General, then Workflow permissions must allow **Read and write**, so the workflow can commit `index.html`.
- **Pages**: publishes from the `main` branch, root folder.

## Files

| Path | What it is |
| --- | --- |
| `index.html` | The published, encrypted dashboard (built; don't edit by hand) |
| `.data-hash` | Fingerprint of the data behind the current `index.html` (built) |
| `abc-scraper/vic2026_booth_scraper.py` | ABC booth-results scraper (standard Python only) |
| `vec-preferences/` | VEC distribution-of-preferences scraper and data for all 88 districts; see its README |
| `census-analysis/` | 2021 Census prep script and data (SA1 counts, mesh block points, variable list) for the demographics tab; see its README |
| `build_encrypted_dashboard.py` | Builds and encrypts the dashboard; see `build_encrypted_dashboard.md` |
| `STATE_ASSEMBLY_2022/` | 2022 Assembly district boundaries (Vicmap, GDA2020 Vicgrid), reused for 2026 |
| `NSW_SED_2021/` | NSW district boundaries, 2021 redistribution, used in 2023 (Spatial Services NSW, GDA2020 NSW Lambert) |
| `nsw2023-booths/` | NSW 2023 first preferences and two-candidate-preferred by booth |
| `nsw-2023/` | NSW booth locations and the script that prepares the NSW data for the build; see its README for what the NSW view has so far |
| `requirements.txt` | Python packages for the build |
| `.github/workflows/refresh-dashboard.yml` | The scheduled refresh |

## Running it locally

```sh
pip install -r requirements.txt
OUT=$(TZ=Australia/Melbourne date +%y%m%d-%H%M)
python3 abc-scraper/vic2026_booth_scraper.py "$OUT"
DASHBOARD_PASSWORD='...' python3 build_encrypted_dashboard.py --data-dir "$OUT"
```

Scrape folders (`yymmdd-hhmm/`), `census-analysis/raw/`, `variables.env` and the unencrypted `polling booth maps.html` are git-ignored, so they can't be committed by accident.
