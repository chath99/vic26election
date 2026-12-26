# NSW 2023 state election: results by polling place

Booth-level results for all 93 NSW Legislative Assembly districts at the 25 March 2023 election, scraped from [sondagio.com](https://sondagio.com/en/nsw-election-2027/booths/) (whose figures come from the NSW Electoral Commission's 2023 check count and two-candidate-preferred count).

Re-run: `python scrape_sondagio_nsw2023.py data`

## Files in `data/`

| File | One row per | Notes |
|---|---|---|
| `nsw2023_districts.csv` | district | TCP pair, number of election-day booths and early voting centres, candidates, source URL |
| `nsw2023_tcp_by_booth.csv` | booth | TCP % for both finalists, swing to `tcp_party_1` since 2019 (same venue and same final pair only), formal first-preference votes |
| `nsw2023_fp_by_booth_long.csv` | booth x candidate | first-preference % of formal votes, `est_votes` = % x formal (approximate, as % is rounded to 0.1) |
| `nsw2023_fp_district_totals.csv` | district x candidate | exact district first-preference votes and % |

`booth_type` is `Election day`, `Early voting centre` or `Other` (postal, absent, enrolment/provisional, TAV). First-preference booth tables on the source cover election-day booths and early voting centres only; postal/absent appear only in the TCP file.

Caveats:
- TCP % is the share of ballots reaching either finalist (NSW has optional preferential voting, so some ballots exhaust). It is blank where the source shows none (e.g. enrolment/provisional rows).
- Booths with zero formal votes on the source (e.g. one in Auburn) have blank `est_votes`.
- `party` is the source's short label; `party_full` is the full party name from the candidate list.
