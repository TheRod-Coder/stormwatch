"""Satellite lightning history for training the predictor (GOES-16 until April 2025, then GOES-19).

Every 3 hours from 2023, it samples two 20-second GLM files just before that time and counts flashes
near Montevideo (under 100 km) and farther out (100 to 400 km), per file. The live check counts the
same way over its last 30 minutes, so the numbers mean the same thing in both places.

Run (heavy, on GitHub Actions): python -m stormwatch.glm_history --out results"""
import argparse
import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from .config import Config
from .lightning import S3_NS, file_start, read_flashes

GOES19_FROM = datetime(2025, 4, 7, tzinfo=timezone.utc)
NEAR_KM = 100


def bucket(t):
    return "https://noaa-goes19.s3.amazonaws.com" if t >= GOES19_FROM else "https://noaa-goes16.s3.amazonaws.com"


def distances(lat, lon, cfg):
    p1, p2 = np.radians(cfg.lat), np.radians(lat)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon - cfg.lon) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def per_file_counts(lat, lon, files, cfg):
    """Flashes per 20-second file under 100 km and 100 to 400 km from home."""
    d = distances(np.asarray(lat, float), np.asarray(lon, float), cfg)
    files = max(files, 1)
    return {"near": float((d < NEAR_KM).sum()) / files,
            "mid": float(((d >= NEAR_KM) & (d <= cfg.watch_radius_km)).sum()) / files}


def keys_before(t0, session):
    """The two files that start in the 10 minutes before t0: the newest, and one about 9 minutes earlier."""
    import xml.etree.ElementTree as ET
    hour = (t0 - timedelta(minutes=10)).replace(minute=0)
    keys = []
    for h in sorted({hour, (t0 - timedelta(seconds=1)).replace(minute=0, second=0)}):
        prefix = f"GLM-L2-LCFA/{h:%Y}/{h.timetuple().tm_yday:03d}/{h:%H}/"
        for attempt in range(3):
            try:
                r = session.get(bucket(t0) + "/", params={"list-type": "2", "prefix": prefix}, timeout=30)
                r.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 2:
                    return []
        keys += [c.find(S3_NS + "Key").text for c in ET.fromstring(r.content).findall(S3_NS + "Contents")]
    timed = sorted((file_start(k), k) for k in keys if file_start(k))
    timed = [(t, k) for t, k in timed if t0 - timedelta(minutes=10) <= t < t0]
    if not timed:
        return []
    newest = timed[-1]
    older = min(timed, key=lambda x: abs((x[0] - (newest[0] - timedelta(minutes=9))).total_seconds()))
    return [newest[1]] if older == newest else [older[1], newest[1]]


def fetch_t0(t0, session):
    blobs = []
    for k in keys_before(t0, session):
        try:
            r = session.get(f"{bucket(t0)}/{k}", timeout=60)
            r.raise_for_status()
            blobs.append(r.content)
        except requests.RequestException:
            pass
    return t0, blobs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=(date.today() - timedelta(days=2)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    args = ap.parse_args(argv)
    cfg = Config()
    s = requests.Session()
    s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=32))
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc)
    times = []
    t = start
    while t < end:
        times.append(t)
        t += timedelta(hours=3)
    out, missing = {}, 0
    def batches():               # a few hundred at a time, so downloaded files don't pile up in memory
        with ThreadPoolExecutor(max_workers=24) as pool:
            for j in range(0, len(times), 240):
                yield from pool.map(lambda t: fetch_t0(t, s), times[j:j + 240])

    for i, (t0, blobs) in enumerate(batches()):
        if not blobs:
            missing += 1
            continue
        lat, lon = [], []
        for b in blobs:                      # netCDF reading stays on this one thread
            try:
                la, lo = read_flashes(b)
                lat.append(la), lon.append(lo)
            except Exception:
                pass
        if lat:
            c = per_file_counts(np.concatenate(lat), np.concatenate(lon), len(lat), cfg)
            out[t0.isoformat()] = [round(c["near"], 2), round(c["mid"], 2)]
        if i % 500 == 0:
            print(f"{t0:%Y-%m-%d}: {len(out)} times done, {missing} missing", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "glm_history.json.gz").write_bytes(gzip.compress(json.dumps(out).encode()))
    print(f"saved {len(out)} times, {missing} without data")


if __name__ == "__main__":
    main()
