#!/usr/bin/env python3
"""
Scrape polling-booth results for every seat in the ABC's Victorian 2026 election results.

How the ABC page is put together (as of Dec 2026):
  1. https://www.abc.net.au/news/elections/vic/2026/results embeds every seat (code, name,
     in-doubt flag, % counted) in its <script id="__NEXT_DATA__"> JSON.
  2. Each seat's "More details" link goes to /news/elections/vic/2026/guide/<code>. That page's
     __NEXT_DATA__ holds the guide HTML, which embeds a Datawrapper locator map under the heading
     "Polling place results" (a second map, "2022 polling place results", is ignored).
  3. The map at https://datawrapper.dwcdn.net/<id>/1/ redirects through published versions
     (/1/ -> /33/ -> /46/ ...). The newest version's data.json lists one "point" marker per booth;
     its tooltip HTML has the booth name, total votes and first-preference % by party.

Party vote counts are ESTIMATES: booth total votes x rounded %. Smaller parties are grouped as
"Others" by the map. Maps cover voting centres only, not postal votes.

Needs Python 3.8+ and no extra packages. Network access to www.abc.net.au and
datawrapper.dwcdn.net is required.

Usage:
  python3 vic2026_booth_scraper.py OUTDIR [--prev PREVIOUS_long.csv] [--seats ALBE,BENA] [--strict]

  --strict exits with code 1 if any seat could not be scraped (used by the GitHub workflow, so a
  partial scrape never reaches the dashboard).

Writes to OUTDIR:
  vic2026_booth_results_long.csv   one row per booth per party
  vic2026_booth_results_wide.csv   one row per booth
  vic2026_booth_map_sources.csv    map id/url, % counted and ABC update time per seat
  vic2026_booth_changes.csv        (only with --prev) rows that changed vs a previous long CSV
  raw/<CODE>_<mapid>.json          raw Datawrapper data, for checking
"""
import argparse, csv, html, json, os, re, sys, time, urllib.request

RESULTS_URL = "https://www.abc.net.au/news/elections/vic/2026/results"
GUIDE_URL = "https://www.abc.net.au/news/elections/vic/2026/guide/{code}"
DW_URL = "https://datawrapper.dwcdn.net/{id}/1/"
UA = {"User-Agent": "Mozilla/5.0"}
COLS = ["electorate_code", "electorate", "booth_id", "booth", "lat", "lon",
        "booth_total_votes", "party", "pct", "est_votes"]


def get(url, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def next_data(page_html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_html, re.S)
    if not m:
        raise ValueError("no __NEXT_DATA__ found in page")
    return m.group(1)


def fetch_electorates():
    s = next_data(get(RESULTS_URL))
    key = '"electorates":'
    i = s.find(key + "[")
    if i < 0:
        raise ValueError("electorate list not found on results page")
    electorates, _ = json.JSONDecoder().raw_decode(s[i + len(key):])
    return electorates


def find_map_id(code):
    d = json.loads(next_data(get(GUIDE_URL.format(code=code.lower()))))
    chunks = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "html" and isinstance(v, str) and "datawrapper" in v:
                    chunks.append(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(d)
    pat = r'<p class="eg2-sh">([^<]*)</p>\s*<div class="eg2-map">.*?datawrapper\.dwcdn\.net/(\w+)/'
    for m in re.finditer(pat, " ".join(chunks), re.S):
        if m.group(1).strip().lower() == "polling place results":
            return m.group(2)
    return None


def latest_version_url(map_id):
    url = DW_URL.format(id=map_id)
    for _ in range(20):
        page = get(url)
        m = re.search(r"url=(https://datawrapper\.dwcdn\.net/\w+/\d+/)", page)
        if m and len(page) < 2000 and m.group(1) != url:
            url = m.group(1)
        else:
            break
    return url


def parse_markers(data, code, name):
    rows = []
    for mk in data.get("markers", []):
        if mk.get("type") != "point":
            continue
        tt = mk.get("tooltip", {}).get("text", "")
        nm = re.search(r"<b[^>]*>(.*?)</b>", tt, re.S)
        booth = html.unescape(nm.group(1).strip()) if nm else ""
        vm = re.search(r">([\d,]+) votes?<", tt)
        votes = int(vm.group(1).replace(",", "")) if vm else None
        parties = re.findall(
            r'text-overflow:ellipsis;">([^<]*)</span>.*?<span style="width:25px[^>]*>([\d.]+)</span>',
            tt, re.S)
        base = dict(electorate_code=code, electorate=name, booth_id=mk.get("id"), booth=booth,
                    lon=mk["coordinates"][0], lat=mk["coordinates"][1], booth_total_votes=votes)
        if not parties:  # e.g. "Polling place result yet to be reported"
            rows.append(dict(base, party="(not yet reported)", pct=None, est_votes=None))
        for p, pct in parties:
            pct = float(pct)
            rows.append(dict(base, party=html.unescape(p), pct=pct,
                             est_votes=round(votes * pct / 100) if votes is not None else None))
    return rows


def write_outputs(out, rows, sources, electorates):
    with open(os.path.join(out, "vic2026_booth_results_long.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r[c] for c in COLS})

    booths = {}
    for r in rows:
        k = (r["electorate_code"], r["booth_id"])
        if k not in booths:
            booths[k] = {c: r[c] for c in COLS[:7]}
            booths[k]["in_doubt"] = electorates[r["electorate_code"]].get("isDoubtful")
            booths[k]["res"] = []
        booths[k]["res"].append("not yet reported" if r["pct"] is None
                                else f"{r['party']} {r['pct']}% (~{r['est_votes']})")
    mx = max((len(v["res"]) for v in booths.values()), default=0)
    with open(os.path.join(out, "vic2026_booth_results_wide.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS[:7] + ["in_doubt"] + [f"result_{i+1}" for i in range(mx)])
        for v in booths.values():
            w.writerow([v[c] for c in COLS[:7]] + [v["in_doubt"]] + v["res"])

    with open(os.path.join(out, "vic2026_booth_map_sources.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["electorate_code", "electorate", "in_doubt", "counted_pct", "abc_updated",
                    "datawrapper_id", "map_url", "booths", "status"])
        for s in sources:
            e = electorates[s["code"]]
            w.writerow([s["code"], e["name"], e.get("isDoubtful"), e.get("counted"), e.get("updated"),
                        s.get("map_id"), s.get("url"), s.get("booths", 0), s["status"]])
    return len(booths)


def load_long(path):
    out = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out.setdefault((r["electorate_code"], r["booth_id"]), {})[r["party"]] = r
    return out


def write_changes(out, prev_path, rows):
    old = load_long(prev_path)
    new = {}
    for r in rows:
        new.setdefault((r["electorate_code"], r["booth_id"]), {})[r["party"]] = \
            {k: ("" if v is None else str(v)) for k, v in r.items()}
    n = 0
    with open(os.path.join(out, "vic2026_booth_changes.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["electorate_code", "electorate", "booth", "party", "old_pct", "new_pct",
                    "old_est_votes", "new_est_votes", "old_booth_total", "new_booth_total", "note"])
        for k in list(new) + [k for k in old if k not in new]:
            o, nw = old.get(k, {}), new.get(k, {})
            ref = next(iter((nw or o).values()))
            ot = next(iter(o.values()))["booth_total_votes"] if o else ""
            nt = next(iter(nw.values()))["booth_total_votes"] if nw else ""
            note = "new booth" if not o else "booth gone" if not nw else ""
            for p in dict.fromkeys(list(nw) + list(o)):
                a, b = o.get(p, {}), nw.get(p, {})
                if a.get("pct") != b.get("pct") or ot != nt or note:
                    w.writerow([k[0], ref["electorate"], ref["booth"], p, a.get("pct", ""),
                                b.get("pct", ""), a.get("est_votes", ""), b.get("est_votes", ""),
                                ot, nt, note])
                    n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir")
    ap.add_argument("--prev", help="previous vic2026_booth_results_long.csv to diff against")
    ap.add_argument("--seats", help="comma-separated seat codes to limit to (e.g. ALBE,BENA)")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between seats (default 0.5)")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any seat could not be scraped")
    a = ap.parse_args()

    os.makedirs(os.path.join(a.outdir, "raw"), exist_ok=True)
    els = fetch_electorates()
    print(f"{len(els)} seats; latest ABC update {max(e.get('updated', '') for e in els)}", flush=True)
    if a.seats:
        want = {s.strip().upper() for s in a.seats.split(",")}
        els = [e for e in els if e["code"] in want]
    electorates = {e["code"]: e for e in els}

    rows, sources = [], []
    for e in els:
        code, name = e["code"], e["name"]
        try:
            mid = find_map_id(code)
            if not mid:
                sources.append(dict(code=code, status="no map found"))
                print(f"{code} {name}: NO MAP", flush=True)
                continue
            url = latest_version_url(mid)
            raw = get(url + "data.json")
            with open(os.path.join(a.outdir, "raw", f"{code}_{mid}.json"), "w") as f:
                f.write(raw)
            r = parse_markers(json.loads(raw), code, name)
            n = len({x["booth_id"] for x in r})
            rows += r
            sources.append(dict(code=code, map_id=mid, url=url, booths=n, status="ok"))
            print(f"{code} {name}: {n} booths ({url})", flush=True)
        except Exception as ex:
            sources.append(dict(code=code, status=f"error: {str(ex)[:200]}"))
            print(f"{code} {name}: ERROR {ex}", file=sys.stderr, flush=True)
        time.sleep(a.delay)

    nb = write_outputs(a.outdir, rows, sources, electorates)
    errs = [s for s in sources if s["status"] != "ok"]
    print(f"Done: {nb} booths, {len(rows)} rows, {len(errs)} seats with problems -> {a.outdir}")
    if a.prev:
        print(f"Changes vs {a.prev}: {write_changes(a.outdir, a.prev, rows)} rows")
    if a.strict and errs:
        sys.exit("Scrape incomplete: " + ", ".join(f"{s['code']} ({s['status']})" for s in errs))


if __name__ == "__main__":
    main()
