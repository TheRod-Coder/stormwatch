"""Met Office lightning chances for Montevideo, free from its open data on AWS (no key, no sign-up).

The Met Office Blended Probabilistic Forecast ("global spot") gives, for about 7,000 named places, the chance
of any lightning in each 3-hour window up to two days ahead. It blends Met Office and other models and is
corrected with recent observations. New runs come four times a day (00, 06, 12, 18 UTC); the bucket keeps 30 days.

Test on its 30-day archive (Nov 20 to Dec 20 2026, Carrasco thunder reports, every run): Brier skill 0.24
within 12 h and 0.13 for 12-36 h ahead. At 30% or more: 8 of 21 thunder windows caught within 12 h with 9 false
ones out of 455 quiet windows. See results/metoffice.md. A small sample, so the weekly Met Office history
workflow keeps saving and re-scoring it (the bucket only keeps 30 days).

Licence: CC BY-SA 4.0, Met Office."""
import argparse
import gzip
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests


BUCKET = "https://met-office-global-spot-probabilities.s3.eu-west-2.amazonaws.com"
PREFIX = "global-spot-probabilities"
VAR = "probability_of_number_of_lightning_flashes_per_unit_area_above_threshold"
KEY_RE = re.compile(r"(\d{8}T\d{4}Z)-B(\d{8}T\d{4}Z)-lightning_flash_accumulation-PT03H\.nc$")
FULL_RUN = 15            # 3-hour windows per run, out to 45 h
LONGEST_LEAD = timedelta(hours=48)     # some runs also upload files for two weeks ahead, sometimes before the near ones
NEAR_KM = 50


def stamp(s):
    return datetime.strptime(s, "%Y%m%dT%H%MZ").replace(tzinfo=timezone.utc)


def run_keys(run, session):
    """The run's 3-hour lightning files, {window end: key}."""
    r = session.get(BUCKET + "/", timeout=30, params={
        "list-type": "2", "max-keys": "1000", "prefix": f"{PREFIX}/{run:%Y/%m/%d}/T{run:%H%M}Z/"})
    r.raise_for_status()
    keys = re.findall(r"<Key>([^<]+)</Key>", r.text)
    ends = {stamp(m.group(1)): k for k in keys if (m := KEY_RE.search(k))}
    return {end: k for end, k in ends.items() if end - run <= LONGEST_LEAD}


def complete(run, ends):
    """Every 3-hour window of the run's first 45 hours is there."""
    return all(run + timedelta(hours=3 * i) in ends for i in range(1, FULL_RUN + 1))


def latest_run(now, session):
    """The newest run that has all its files (they arrive over an hour or so)."""
    run = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=now.hour % 6)
    for _ in range(8):
        keys = run_keys(run, session)
        if complete(run, keys):
            return run, keys
        run -= timedelta(hours=6)
    raise RuntimeError("no complete Met Office run in the last two days")


def read_chances(content, lat, lon):
    """Chance at the nearest place, and the highest within NEAR_KM."""
    import netCDF4
    with netCDF4.Dataset("mo", memory=content) as d:
        la, lo = d["latitude"][:].astype(float), d["longitude"][:].astype(float)
        p = np.asarray(d.variables[VAR][:], dtype=float)
    r = np.pi / 180
    h = np.sin((la - lat) * r / 2) ** 2 + np.cos(lat * r) * np.cos(la * r) * np.sin((lo - lon) * r / 2) ** 2
    km = 2 * 6371 * np.arcsin(np.sqrt(h))
    i = int(np.argmin(km))
    return {"chance": round(float(p[i]), 3), "near": round(float(p[km <= NEAR_KM].max()), 3),
            "site_km": round(float(km[i]))}


def fetch_metoffice(cfg, now=None, session=None, previous=None):
    """previous: the last published metoffice block; reused while no newer run is out."""
    s = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    run, keys = latest_run(now, s)
    if previous and previous.get("run") == run.isoformat():
        windows = [w for w in previous["windows"] if datetime.fromisoformat(w["end"]) > now]
        if {end for end in keys if end > now} <= {datetime.fromisoformat(w["end"]) for w in windows}:
            return {**{k: v for k, v in previous.items() if k != "from"}, "windows": windows}
    windows = []
    for end in sorted(keys):
        if end <= now:
            continue
        r = s.get(f"{BUCKET}/{keys[end]}", timeout=60)
        r.raise_for_status()
        c = read_chances(r.content, cfg.lat, cfg.lon)
        c.pop("site_km")
        windows.append({"start": (end - timedelta(hours=3)).isoformat(), "end": end.isoformat(), **c})
    return {"run": run.isoformat(), "windows": windows}


def first_high(mo, at_least):
    return next((w for w in (mo or {}).get("windows", []) if w["chance"] >= at_least), None)


# ---- history: the bucket keeps only 30 days, so save what we can for later scoring ----

def history_main():
    ap = argparse.ArgumentParser(description="Save Met Office lightning chances for Carrasco from the 30-day archive")
    ap.add_argument("--out", type=Path, default=Path("results/metoffice_history.json.gz"))
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--report", type=Path, help="also score the saved history against Carrasco thunder, to this file")
    args = ap.parse_args()
    from .config import Config
    cfg, s = Config(), requests.Session()
    cfg.lat, cfg.lon = round(cfg.lat, 1), round(cfg.lon, 1)
    rows = json.loads(gzip.decompress(args.out.read_bytes())) if args.out.exists() else []
    have = {(r["run"], r["end"]) for r in rows}
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=args.days)).replace(hour=0, minute=0, second=0, microsecond=0)
    todo = []
    run = start
    while run < now:
        try:
            keys = run_keys(run, s)
        except requests.RequestException as e:
            print(f"::notice::Met Office {run:%Y-%m-%d %H}Z skipped: {type(e).__name__}")
            keys = {}
        todo += [(run, end, key) for end, key in keys.items() if (run.isoformat(), end.isoformat()) not in have]
        run += timedelta(hours=6)

    def download(item):
        try:
            r = requests.get(f"{BUCKET}/{item[2]}", timeout=60)
            return r.content if r.ok else None
        except requests.RequestException:
            return None

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:     # download in threads, read one at a time (netCDF is not thread-safe)
        for (run, end, _), content in zip(todo, ex.map(download, todo)):
            if content:
                c = read_chances(content, cfg.lat, cfg.lon)
                rows.append({"run": run.isoformat(), "end": end.isoformat(), "chance": c["chance"], "near": c["near"]})
    rows.sort(key=lambda r: (r["run"], r["end"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(gzip.compress(json.dumps(rows, separators=(",", ":")).encode()))
    print(f"{len(rows)} Met Office windows saved")
    if args.report:
        args.report.write_text(score_report(rows, s))


def score(rows, thunder):
    """Brier skill and hits per lead time. thunder: report times (UTC) with TS at Carrasco."""
    thunder = sorted(thunder)
    last = thunder[-1] if thunder else None
    out = []
    for lo, hi, name in ((0, 12, "next 12 h"), (12, 36, "12-36 h ahead")):
        sub = []
        for r in rows:
            run, end = datetime.fromisoformat(r["run"]), datetime.fromisoformat(r["end"])
            if lo < (end - run).total_seconds() / 3600 <= hi:
                sub.append((r["chance"], any(end - timedelta(hours=3) < t <= end for t in thunder), end))
        if not sub:
            continue
        base = sum(t for _, t, _ in sub) / len(sub)
        bs = sum((p - t) ** 2 for p, t, _ in sub) / len(sub)
        bc = sum((base - t) ** 2 for _, t, _ in sub) / len(sub) or 1
        row = {"lead": name, "windows": len(sub), "thunder": sum(t for _, t, _ in sub),
               "brier_skill": round(1 - bs / bc, 2), "cuts": {}}
        for cut in (0.1, 0.2, 0.3, 0.4):
            row["cuts"][cut] = (sum(1 for p, t, _ in sub if p >= cut and t), sum(1 for p, t, _ in sub if p >= cut and not t))
        out.append(row)
    return out


def score_report(rows, session):
    from .upstream import fetch_rows
    first = min(datetime.fromisoformat(r["run"]) for r in rows)
    now = datetime.now(timezone.utc)
    obs = fetch_rows(first, now, session, stations=["SUMU"], retries=3)
    thunder = [o["t"] for o in obs if "TS" in o["wx"]]
    rows = [r for r in rows if datetime.fromisoformat(r["end"]) <= max(o["t"] for o in obs)]
    lines = ["# Met Office lightning chance vs Carrasco thunder", "",
             f"Runs {first:%Y-%m-%d} to {now:%Y-%m-%d}, 3-hour windows. A window counts as thunder when a Carrasco",
             "report in it says TS. Brier skill compares with always forecasting the average thunder share.", "",
             "| Lead | Windows | Thunder windows | Brier skill | At 20%: hits / false | At 30%: hits / false |",
             "|---|---|---|---|---|---|"]
    for r in score(rows, thunder):
        c = r["cuts"]
        lines.append(f"| {r['lead']} | {r['windows']} | {r['thunder']} | {r['brier_skill']} | "
                     f"{c[0.2][0]} / {c[0.2][1]} | {c[0.3][0]} / {c[0.3][1]} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    history_main()
