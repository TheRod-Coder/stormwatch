"""Replay the lightning rules on past satellite lightning (GOES GLM, every 20-second file).

For every 10 minutes it asks each rule "storm at home soon?" and checks whether lightning really came within
20 km of home in the next 2 h (and 8 h). Steps with lightning already within 20 km are skipped: every rule
says "storm now" there. A month of files is about 130,000 downloads and takes ~20 minutes.

  python -m stormwatch.tracker_replay --start 2026-11-20 --days 31 --out results/tracker.md"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from .config import Config
from .glm_history import distances
from .lightning import clusters, download, file_start, list_keys, near_mask, read_flashes, track


def grab(start, hours, cfg, session):
    keys = [k for i in range(hours) for k in list_keys(start + timedelta(hours=i), session)]
    lat, lon, t = [], [], []
    with ThreadPoolExecutor(16) as ex:
        for k, b in zip(keys, ex.map(lambda k: download(k, session), keys)):
            la, lo = read_flashes(b)
            m = near_mask(la, lo, cfg)
            lat.append(la[m]); lon.append(lo[m]); t.append(np.full(int(m.sum()), file_start(k).timestamp()))
    if not lat:
        return np.empty(0), np.empty(0), np.empty(0)
    return np.concatenate(lat), np.concatenate(lon), np.concatenate(t)


def replay(lat, lon, t, cfg):
    d = distances(lat, lon, cfg)
    near = t[d < 20]
    e0, e1 = cfg.earlier_minutes
    rules = {"old: tracker arrival within 1 h": [], "new: lightning within 60 km growing": [],
             "old: tracker arrival within 8 h, or the above": [], "new: lightning within 150 km growing, or the above": []}
    truth2, truth8 = [], []
    (k1, k2), (m1, m2) = cfg.growth_rings, cfg.growth_min_flashes
    for now in np.arange(t.min() + 5400, t.max() - 8 * 3600, 600):
        m = (t >= now - cfg.recent_minutes * 60) & (t < now)
        if not m.any() or ((near > now - 600) & (near <= now)).any():
            continue
        me = (t >= now - e1 * 60) & (t < now - e0 * 60)
        truth2.append(bool(((near > now) & (near <= now + 7200)).any()))
        truth8.append(bool(((near > now) & (near <= now + 8 * 3600)).any()))
        st = track(clusters(lat[m], lon[m], cfg), clusters(lat[me], lon[me], cfg), (e0 + e1) / 2 - cfg.recent_minutes / 2, cfg)
        etas = [s["eta_hours"] for s in st[:3] if s["eta_hours"] is not None and s["nearest_km"] > cfg.overhead_km]
        dm, de = d[m], d[me]
        g1 = (dm < k1).sum() >= m1 and (dm < k1).sum() > (de < k1).sum()
        g2 = (dm < k2).sum() >= m2 and (dm < k2).sum() > (de < k2).sum()
        old1 = any(e <= 1 for e in etas)
        rules["old: tracker arrival within 1 h"].append(old1)
        rules["new: lightning within 60 km growing"].append(bool(g1))
        rules["old: tracker arrival within 8 h, or the above"].append(old1 or any(e <= 8 for e in etas))
        rules["new: lightning within 150 km growing, or the above"].append(bool(g1 or g2))
    return rules, np.array(truth2), np.array(truth8)


def report(rules, t2, t8, start, days):
    lines = ["# Lightning rules replayed", "",
             f"{days} days from {start:%Y-%m-%d}, every 10 minutes with lightning within 400 km and none yet within "
             f"20 km ({len(t2)} steps). Right = lightning did come within 20 km of home in that time. Caught = share of "
             "steps before such lightning that the rule flagged.", "",
             "| Rule | Steps flagged | Right within 2 h | Caught (2 h) | Right within 8 h | Caught (8 h) |", "|---|---|---|---|---|---|"]
    for name, flags in rules.items():
        f = np.array(flags)
        n = int(f.sum())
        lines.append(f"| {name} | {n} | {(f & t2).sum() / max(n, 1):.0%} | {(f & t2).sum() / max(t2.sum(), 1):.0%} | "
                     f"{(f & t8).sum() / max(n, 1):.0%} | {(f & t8).sum() / max(t8.sum(), 1):.0%} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--days", type=int, default=31)
    ap.add_argument("--out", type=Path, default=Path("results/tracker.md"))
    args = ap.parse_args(argv)
    cfg, s = Config(), requests.Session()
    cfg.lat, cfg.lon = round(cfg.lat, 1), round(cfg.lon, 1)
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    parts = [grab(start + timedelta(days=i), 24, cfg, s) for i in range(args.days)]
    lat, lon, t = (np.concatenate([p[j] for p in parts]) for j in range(3))
    rules, t2, t8 = replay(lat, lon, t, cfg)
    args.out.write_text(report(rules, t2, t8, start, args.days))
    print(args.out.read_text())


if __name__ == "__main__":
    main()
