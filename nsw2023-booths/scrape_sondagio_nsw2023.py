"""Scrape NSW 2023 state election results by polling place from sondagio.com.

Source pages: https://sondagio.com/en/nsw-election-2027/booths/<district>/
(sondagio's figures come from the NSW Electoral Commission's 2023 check count).

Writes into an output folder (default: ./out):
  nsw2023_tcp_by_booth.csv        two-candidate-preferred %, swing, formal votes
  nsw2023_fp_by_booth_long.csv    first-preference % per candidate per booth
  nsw2023_fp_district_totals.csv  district first-preference totals per candidate
  nsw2023_districts.csv           one row per district: TCP pair, booth counts

Usage: python scrape_sondagio_nsw2023.py [out_dir]
"""
import csv
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://sondagio.com"
INDEX = BASE + "/en/nsw-election-2027/booths/"
HEADERS = {"User-Agent": "Mozilla/5.0 (booth-results research script)"}


def num(s):
    s = s.strip().replace(",", "").replace("\u2212", "-").replace("\u2013", "")
    if s in ("", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def get(session, url):
    for attempt in range(4):
        try:
            r = session.get(url, headers=HEADERS, timeout=60)
            if r.status_code == 200:
                return r.text
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"failed to fetch {url}")


def district_links(session):
    soup = BeautifulSoup(get(session, INDEX), "html.parser")
    slugs = []
    for a in soup.find_all("a", href=True):
        m = re.fullmatch(r"/en/nsw-election-2027/booths/([a-z0-9-]+)/", a["href"])
        if m and m.group(1) not in slugs:
            slugs.append(m.group(1))
    return slugs


def section_of(table):
    h = table.find_previous("h2")
    return h.get_text(" ", strip=True) if h else ""


def subsection_of(table):
    h = table.find_previous(["h3", "h4"])
    return h.get_text(" ", strip=True) if h else ""


BOOTH_TYPE = {
    "Election-day booths": "Election day",
    "Early voting centres": "Early voting centre",
    "Postal, absent and other votes": "Other",
}


def parse_district(html, slug):
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    district = h1.get_text(" ", strip=True) if h1 else slug
    district = re.sub(r"\s*booth results.*$", "", district).strip() or slug

    tcp_rows, fp_rows, totals = [], [], []
    tcp_parties = None
    candidates = []  # (name, party) in summary order

    tables = soup.find_all("table")
    # First pass: candidate summary table (headers Candidate/Votes/%)
    for t in tables:
        heads = [th.get_text(" ", strip=True) for th in t.find_all("th")]
        if heads[:1] == ["Candidate"]:
            for tr in t.find("tbody").find_all("tr"):
                tds = tr.find_all("td")
                cand = tds[0]
                parts = [x for x in cand.stripped_strings]
                name = parts[0] if parts else ""
                party = " ".join(parts[1:]) if len(parts) > 1 else ""
                votes, pct = num(tds[1].get_text()), num(tds[2].get_text())
                candidates.append((name, party))
                totals.append({"district": district, "candidate": name, "party": party,
                               "votes": int(votes) if votes is not None else None, "pct": pct})

    for t in tables:
        heads = [th.get_text(" ", strip=True) for th in t.find_all("th")]
        if not heads or heads[0] != "Booth":
            continue
        sec = section_of(t)
        btype = BOOTH_TYPE.get(subsection_of(t), subsection_of(t))
        body = t.find("tbody") or t
        if sec.startswith("Two-candidate"):
            p1, p2 = heads[1], heads[2]
            tcp_parties = (p1, p2)
            for tr in body.find_all("tr"):
                tds = tr.find_all("td")
                if len(tds) < 5:
                    continue
                names = list(tds[0].stripped_strings)
                tcp_rows.append({
                    "district": district, "booth_type": btype,
                    "booth": names[0] if names else "",
                    "booth_full_name": names[1] if len(names) > 1 else (names[0] if names else ""),
                    "tcp_party_1": p1, "tcp_pct_1": num(tds[1].get_text()),
                    "tcp_party_2": p2, "tcp_pct_2": num(tds[2].get_text()),
                    "swing_to_party_1": num(tds[3].get_text()),
                    "formal_votes": num(tds[4].get_text()),
                })
        elif sec.startswith("First preferences"):
            cols = heads[1:-1]  # party columns, last is Formal
            # columns use short party labels in the same order as the candidate
            # summary table, so map them by position (checked against totals)
            if len(cols) == len(candidates):
                col_cands = candidates
            else:
                col_cands = [("", "")] * len(cols)
            for tr in body.find_all("tr"):
                tds = tr.find_all("td")
                if len(tds) != len(heads):
                    continue
                names = list(tds[0].stripped_strings)
                booth = names[0] if names else ""
                formal = num(tds[-1].get_text())
                for i, c in enumerate(cols):
                    pct = num(tds[i + 1].get_text())
                    fp_rows.append({
                        "district": district, "booth_type": btype, "booth": booth,
                        "candidate": col_cands[i][0], "party": c,
                        "party_full": col_cands[i][1], "pct": pct,
                        "est_votes": round(pct * formal / 100) if pct is not None and formal else None,
                        "formal_votes": formal,
                    })

    # booth full names come from the TCP table; attach to first-pref rows
    full = {(r["booth_type"], r["booth"]): r["booth_full_name"] for r in tcp_rows}
    for r in fp_rows:
        r["booth_full_name"] = full.get((r["booth_type"], r["booth"]), "")

    summary = {
        "district": district, "slug": slug,
        "tcp_party_1": tcp_parties[0] if tcp_parties else "",
        "tcp_party_2": tcp_parties[1] if tcp_parties else "",
        "n_election_day_booths": sum(r["booth_type"] == "Election day" for r in tcp_rows),
        "n_early_voting_centres": sum(r["booth_type"] == "Early voting centre" for r in tcp_rows),
        "n_candidates": len(candidates),
        "url": f"{INDEX}{slug}/",
    }
    return summary, tcp_rows, fp_rows, totals


def write(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else (int(r[k]) if isinstance(r[k], float) and k in ("formal_votes",) else r[k])) for k in fields})


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "out")
    out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    slugs = district_links(s)
    print(f"{len(slugs)} districts")
    summaries, tcp, fp, tot = [], [], [], []
    for i, slug in enumerate(slugs, 1):
        sm, a, b, c = parse_district(get(s, f"{INDEX}{slug}/"), slug)
        summaries.append(sm); tcp += a; fp += b; tot += c
        print(f"[{i}/{len(slugs)}] {sm['district']}: {len(a)} TCP rows, {len(b)} FP rows")
        time.sleep(0.5)
    write(out / "nsw2023_districts.csv", summaries, list(summaries[0]))
    write(out / "nsw2023_tcp_by_booth.csv", tcp,
          ["district", "booth_type", "booth", "booth_full_name", "tcp_party_1", "tcp_pct_1",
           "tcp_party_2", "tcp_pct_2", "swing_to_party_1", "formal_votes"])
    write(out / "nsw2023_fp_by_booth_long.csv", fp,
          ["district", "booth_type", "booth", "booth_full_name", "candidate", "party", "party_full", "pct",
           "est_votes", "formal_votes"])
    write(out / "nsw2023_fp_district_totals.csv", tot, ["district", "candidate", "party", "votes", "pct"])


if __name__ == "__main__":
    main()
