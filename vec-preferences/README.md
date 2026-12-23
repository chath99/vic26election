# VEC preference distributions

The final distribution of preferences for all 88 Legislative Assembly districts at the 2026 Victorian state election, scraped from the VEC's district results pages. For example, [Lara](https://www.vec.vic.gov.au/results/2026-results/district-election-page/results-by-district/lara-district-results/lara-results-distribution).

These are the VEC's declared results, last updated 18 Dec 2026, unlike its "Results by Voting Centre" spreadsheets, which stopped at the 1 Dec count. The dashboard's **Preference distribution** tab is built from these files.

## Files

| File | What it holds |
| --- | --- |
| `vec2026_preference_distribution.py` | The scraper (standard Python only) |
| `data/vic2026_dop_counts.csv` | Every number in every distribution table: one row per district x count x candidate. Count 0 is first preferences, and count n is after the n-th exclusion. `row_type` is `first_preferences`, `transfer`, `progressive_total` or `final_total` |
| `data/vic2026_dop_flows.csv` | Where each excluded candidate's ballot papers went: one row per exclusion x receiving candidate, with `share_pct` of that transfer |
| `data/vic2026_dop_summary.csv` | One row per district: enrolment, formal/informal votes, votes needed, the winner, the final two with votes, % and margin, whether the winner trailed on first preferences, and the exclusion order |

Party codes (ALP, LIB, GRN, ...) and the four-letter seat codes match the ABC booth data. Five parties the ABC data doesn't code get codes of our own: CAN (Climate Action Now), FPP (Free Palestine), AVF (I'm Voting to Avoid the Fine), SVC (Safety Victoria – Violent Crime Prevention) and REP (The Republican). Independents are labelled by surname.

A transfer moves all of an excluded candidate's ballot papers at that point. For candidates excluded after the first one, that includes ballots they had received from earlier exclusions, not only their own first preferences.

## Checks

The scraper stops on any district where:
- a transfer doesn't add up to the ballot papers moved,
- the papers moved don't equal the excluded candidate's total,
- a running total isn't the previous total plus the transfer, or doesn't add to the formal vote,
- the winner doesn't match the VEC's elected member or has fewer votes than needed.

## Re-running

```sh
python3 vec-preferences/vec2026_preference_distribution.py vec-preferences/data
```

The downloaded pages are saved to `data/raw/`, which is git-ignored.
