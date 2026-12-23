#!/usr/bin/env python3
"""
Scrape the full distribution of preferences for all 88 Legislative Assembly districts at the 2026
Victorian state election from the VEC's district results pages, e.g.
https://www.vec.vic.gov.au/results/2026-results/district-election-page/results-by-district/Lara-District-results/Lara-results-distribution

Each page has one table: first preference votes, then for each excluded candidate the ballot papers
transferred to each remaining candidate, a progressive total after each exclusion, and the final
total of the last two candidates. Every table is checked to add up before it is written.

Writes to OUTDIR:
  vic2026_dop_counts.csv     every number in every table: one row per district x count x candidate.
                             count 0 = first preferences; count n = after the n-th exclusion.
                             row_type: first_preferences | transfer | progressive_total | final_total
  vic2026_dop_flows.csv      one row per exclusion x receiving candidate: where each excluded
                             candidate's ballot papers went, with the share of that transfer
  vic2026_dop_summary.csv    one row per district: enrolment, formal/informal/total votes, quota,
                             elected member, final two candidates with votes, % and margin,
                             exclusion order
  raw/<District>.html        the pages as downloaded, for checking

Party codes (ALP, LIB, GRN, ...) are the ABC's, as used by abc-scraper/vic2026_booth_scraper.py,
plus CAN, FPP, AVF, SVC and REP for five parties the ABC data doesn't code; independents get their surname. Electorate codes are the ABC's four-letter codes.

Needs Python 3.8+ and no extra packages. Network access to www.vec.vic.gov.au.

Usage:
  python3 vec2026_preference_distribution.py OUTDIR [--districts Lara,Melton]
"""
import argparse, csv, html, os, re, sys, time, urllib.request

BASE = "https://www.vec.vic.gov.au"
INDEX = BASE + "/results/2026-results/district-election-page"
UA = {"User-Agent": "Mozilla/5.0"}

PARTY_CODES = {
    "Animal Justice Party": "AJP", "Australian Democrats": "DEM", "Australian Labor Party": "ALP",
    "Citizens Party": "CIT", "Family First": "FFP", "Labour DLP": "DLP", "Legalise Cannabis Victoria": "LCA",
    "Liberal": "LIB", "Libertarian (formerly Liberal Democrats)": "LDP", "One Nation Victoria": "ONP",
    "Shooters, Fishers and Farmers Party Victoria": "SFF", "Socialist Alliance": "SAL", "The Greens": "GRN",
    "The Nationals": "NAT", "The West Party": "TWP", "Victorian Socialists": "VS",
    # Not in the ABC data (never in a booth's top 5): short codes of our own
    "Climate Action Now": "CAN", "Free Palestine": "FPP", "I'm Voting to Avoid the Fine": "AVF",
    "Safety Victoria – Violent Crime Prevention": "SVC", "The Republican": "REP",
}
ELECTORATE_CODES = {
    "Albert Park": "ALBE", "Ashwood": "ASHW", "Bass": "BASS", "Bayswater": "BAYS", "Bellarine": "BELL",
    "Benambra": "BENA", "Bendigo East": "BEEA", "Bendigo West": "BEWE", "Bentleigh": "BENT", "Berwick": "BERW",
    "Box Hill": "BOXH", "Brighton": "BRIG", "Broadmeadows": "BROA", "Brunswick": "BRUN", "Bulleen": "BULL",
    "Bundoora": "BUND", "Carrum": "CARR", "Caulfield": "CAUL", "Clarinda": "CLAR", "Cranbourne": "CRAN",
    "Croydon": "CROY", "Dandenong": "DAND", "Eildon": "EILD", "Eltham": "ELTH", "Essendon": "ESSE",
    "Eureka": "EURE", "Euroa": "EURO", "Evelyn": "EVEL", "Footscray": "FOOT", "Frankston": "FRAN",
    "Geelong": "GEEL", "Gippsland East": "GIEA", "Gippsland South": "GISO", "Glen Waverley": "GLEN",
    "Greenvale": "GREE", "Hastings": "HAST", "Hawthorn": "HAWT", "Ivanhoe": "IVAN", "Kalkallo": "KALK",
    "Kew": "KEW", "Kororoit": "KORO", "Lara": "LARA", "Laverton": "LAVE", "Lowan": "LOWA", "Macedon": "MACE",
    "Malvern": "MALV", "Melbourne": "MELB", "Melton": "MELT", "Mildura": "MILD", "Mill Park": "MILL",
    "Monbulk": "MONB", "Mordialloc": "MORD", "Mornington": "MORN", "Morwell": "MORW", "Mulgrave": "MULG",
    "Murray Plains": "MURR", "Narracan": "NARR", "Narre Warren North": "NANO", "Narre Warren South": "NASO",
    "Nepean": "NEPE", "Niddrie": "NIDD", "Northcote": "NORT", "Oakleigh": "OAKL", "Ovens Valley": "OVEN",
    "Pakenham": "PAKE", "Pascoe Vale": "PASC", "Point Cook": "POIN", "Polwarth": "POLW", "Prahran": "PRAH",
    "Preston": "PRES", "Richmond": "RICH", "Ringwood": "RING", "Ripon": "RIPO", "Rowville": "ROWV",
    "Sandringham": "SAND", "Shepparton": "SHEP", "South Barwon": "SOBA", "South-West Coast": "SOCO",
    "St Albans": "STAL", "Sunbury": "SUNB", "Sydenham": "SYDE", "Tarneit": "TARN", "Thomastown": "THOM",
    "Warrandyte": "WARR", "Wendouree": "WEND", "Werribee": "WERR", "Williamstown": "WILL", "Yan Yean": "YANY",
}


def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def text(fragment):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment))).strip()


def num(s):
    s = s.replace(",", "").strip()
    return int(s) if re.fullmatch(r"-?\d+", s) else None


def split_candidate(cell_html, parties):
    """Header cell 'SURNAME, Given Party' -> (name, party). The party is whatever follows the name."""
    t = text(cell_html)
    for p in sorted(parties, key=len, reverse=True):
        if t.endswith(" " + p):
            return t[: -len(p) - 1].strip(), p
    return t, ""


def party_code(name, party):
    if party:
        return PARTY_CODES.get(party, party)
    surname = name.split(",")[0].strip().title()
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), surname)   # McKEEMAN -> McKeeman


def parse_page(page, district, known_parties):
    body = text(page)
    facts = {}
    for key, pat in [("enrolment", r"Total enrolled voters:\s*([\d,]+)"), ("formal", r"Formal votes:\s*([\d,]+)"),
                     ("informal", r"Informal votes:\s*([\d,]+)"), ("total", r"Total votes:\s*([\d,]+)"),
                     ("quota", r"needed to be the successful candidate:\s*([\d,]+)")]:
        m = re.search(pat, body)
        facts[key] = num(m.group(1)) if m else None
    m = re.search(r"Elected member\s+(.+?)\s+Votes counted", body)
    facts["elected_text"] = m.group(1).strip() if m else ""

    tables = re.findall(r"<table.*?</table>", page, re.S)
    if len(tables) != 1:
        raise ValueError(f"expected 1 table, found {len(tables)}")
    rows = re.findall(r"<tr.*?</tr>", tables[0], re.S)
    head = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", rows[0], re.S)
    cands = [split_candidate(c, known_parties) for c in head[1:]]
    if text(head[-1]).lower() != "total":
        raise ValueError("last column is not Total")
    cands = cands[:-1]
    grid = []
    for r in rows[1:]:
        cells = [text(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)]
        if cells:
            grid.append(cells)
    return facts, cands, grid


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir")
    ap.add_argument("--districts", help="comma-separated district names to limit to")
    ap.add_argument("--delay", type=float, default=0.4)
    a = ap.parse_args()
    os.makedirs(os.path.join(a.outdir, "raw"), exist_ok=True)

    index = get(INDEX)
    links = sorted(set(re.findall(r'href="(/results/2026-results/district-election-page/results-by-district/([^"/#]+)-District-results)"', index)))
    if a.districts:
        want = {d.strip().lower().replace(" ", "-") for d in a.districts.split(",")}
        links = [l for l in links if l[1].lower() in want]
    elif len(links) != 88:
        sys.exit(f"Expected 88 district pages, found {len(links)}")

    known_parties = set(PARTY_CODES) | {"Climate Action Now", "Free Palestine", "I'm Voting to Avoid the Fine",
                                        "Safety Victoria – Violent Crime Prevention", "The Republican"}
    counts, flows, summary, problems = [], [], [], []
    for path, slug in links:
        district = slug.replace("-", " ")
        if district == "South West Coast":
            district = "South-West Coast"
        try:
            dpage = get(BASE + path)
            m = re.search(r'href="([^"]*-results-distribution)"', dpage)
            if not m:
                raise ValueError("no distribution link on the district page")
            url = BASE + m.group(1) if m.group(1).startswith("/") else m.group(1)
            page = get(url)
            with open(os.path.join(a.outdir, "raw", f"{district}.html"), "w") as f:
                f.write(page)
            facts, cands, grid = parse_page(page, district, known_parties)
            code = ELECTORATE_CODES.get(district, "")
            n = len(cands)
            labels = [party_code(nm, p) for nm, p in cands]
            ex_order, count, exhausted_col = [], 0, None
            remaining = set(range(n))
            prev_total, last_transfer = None, {}
            for cells in grid:
                label, vals, total = cells[0], cells[1:1 + n], num(cells[1 + n]) if len(cells) > n else None
                lo = label.lower()
                if lo.startswith("first preference"):
                    rtype = "first_preferences"
                elif "transferred from" in lo:
                    rtype, count = "transfer", count + 1
                elif lo.startswith("progressive total"):
                    rtype = "progressive_total"
                elif lo.startswith("final total"):
                    rtype = "final_total"
                else:
                    raise ValueError(f"unknown row: {label}")
                excluded = None
                if rtype == "transfer":
                    m2 = re.search(r"([\d,]+) ballot papers transferred from .*? excluded candidate, (.+)$", label)
                    papers, ex_name = num(m2.group(1)), m2.group(2).strip()
                    ex_idx = next(i for i, (nm, _) in enumerate(cands) if nm == ex_name)
                    if vals[ex_idx] != "Excluded":
                        raise ValueError(f"{ex_name} not marked Excluded")
                    ex_order.append(ex_idx)
                    remaining.discard(ex_idx)
                    got = {i: num(v) for i, v in enumerate(vals) if i in remaining and num(v) is not None}
                    if sum(got.values()) != papers or total != papers:
                        raise ValueError(f"transfer {count} does not add up: {sum(got.values())} vs {papers}")
                    if prev_total and papers != prev_total[ex_idx]:
                        raise ValueError(f"transfer {count}: {papers} papers but {ex_name} had {prev_total[ex_idx]}")
                    for i, v in got.items():
                        flows.append(dict(electorate_code=code, electorate=district, count=count,
                                          from_candidate=ex_name, from_party=cands[ex_idx][1], from_code=labels[ex_idx],
                                          ballot_papers=papers, to_candidate=cands[i][0], to_party=cands[i][1],
                                          to_code=labels[i], votes=v, share_pct=round(100 * v / papers, 2) if papers else ""))
                    last_transfer = got
                    excluded = ex_name
                else:
                    vv = {i: num(v) for i, v in enumerate(vals) if num(v) is not None}
                    if sum(vv.values()) != total or total != facts["formal"]:
                        raise ValueError(f"{rtype} at count {count} adds to {sum(vv.values())}, total {total}, formal {facts['formal']}")
                    if rtype in ("progressive_total", "final_total"):
                        bad = [cands[i][0] for i in remaining if vv.get(i) != prev_total[i] + last_transfer.get(i, 0)]
                        if bad or set(vv) != remaining:
                            raise ValueError(f"{rtype} at count {count} is not previous total + transfer for {bad}")
                    prev_total = {i: vv.get(i, 0) for i in range(n)}
                for i, v in enumerate(vals):
                    if num(v) is None and v != "Excluded":
                        continue
                    counts.append(dict(electorate_code=code, electorate=district, count=count, row_type=rtype,
                                       excluded_candidate=excluded or "", candidate=cands[i][0], party=cands[i][1],
                                       party_code=labels[i], votes=num(v) if v != "Excluded" else "",
                                       status="excluded" if v == "Excluded" else "", row_total=total))
            final = {i: num(v) for i, v in enumerate(grid[-1][1:1 + n]) if num(v) is not None}
            if not grid[-1][0].lower().startswith("final total") or len(final) != 2:
                raise ValueError("last row is not a final total of two candidates")
            (w, wv), (l, lv) = sorted(final.items(), key=lambda kv: -kv[1])
            if facts["elected_text"] and not facts["elected_text"].startswith(cands[w][0]):
                raise ValueError(f"winner {cands[w][0]} does not match elected member '{facts['elected_text']}'")
            if facts["quota"] and wv < facts["quota"]:
                raise ValueError(f"winner has {wv}, below the {facts['quota']} needed")
            first = {i: num(v) for i, v in enumerate(grid[0][1:1 + n])}
            fw = max(first, key=first.get)
            summary.append(dict(electorate_code=code, electorate=district, enrolment=facts["enrolment"],
                                formal_votes=facts["formal"], informal_votes=facts["informal"], total_votes=facts["total"],
                                votes_needed=facts["quota"], candidates=n, exclusions=len(ex_order),
                                elected=cands[w][0], elected_party=cands[w][1], elected_code=labels[w],
                                elected_first_pref=first[w], elected_first_pref_pct=round(100 * first[w] / facts["formal"], 2),
                                first_pref_leader=cands[fw][0], first_pref_leader_code=labels[fw],
                                won_from_behind=fw != w,
                                final_winner_votes=wv, final_winner_pct=round(100 * wv / facts["formal"], 2),
                                runner_up=cands[l][0], runner_up_party=cands[l][1], runner_up_code=labels[l],
                                final_runner_up_votes=lv, final_runner_up_pct=round(100 * lv / facts["formal"], 2),
                                margin_votes=wv - lv, margin_pct=round(100 * (wv - facts['formal'] / 2) / facts['formal'], 2),
                                exclusion_order=" > ".join(labels[i] for i in ex_order), url=url))
            print(f"{district}: {n} candidates, {len(ex_order)} exclusions, {labels[w]} {wv:,} v {labels[l]} {lv:,}", flush=True)
        except Exception as ex:
            problems.append((district, str(ex)))
            print(f"{district}: ERROR {ex}", file=sys.stderr, flush=True)
        time.sleep(a.delay)

    def write(name, rows):
        if not rows:
            return
        with open(os.path.join(a.outdir, name), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    write("vic2026_dop_counts.csv", counts)
    write("vic2026_dop_flows.csv", flows)
    write("vic2026_dop_summary.csv", summary)
    print(f"Done: {len(summary)} districts, {len(counts)} count rows, {len(flows)} flow rows; {len(problems)} problems")
    if problems:
        for d, e in problems:
            print(f"  {d}: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
