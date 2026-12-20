"""Dense satellite lightning history: one 20-second GLM file every 10 minutes since 2023.

For each sample it keeps flash counts in rings around Montevideo (under 20 km, 20-100, 100-200, 200-400 km)
and the mean distance of flashes within 400 km. The predictor uses it two ways:
  - truth: lightning within 20 km means a storm overhead, even when Carrasco airport didn't report thunder;
  - movement: is lightning nearby growing and getting closer over the last 90 minutes?

Run (heavy, on GitHub Actions): python -m stormwatch.glm_dense --out results"""
import argparse
import gzip
import json
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from .config import Config
from .glm_history import bucket, distances
from .lightning import S3_NS, file_start, read_flashes

RINGS = [20, 100, 200, 400]          # km; counts are for "under 20", "20 to 100", "100 to 200", "200 to 400"
STEP_MIN = 10


def ring_counts(lat, lon, cfg):
    """[n under 20 km, n 20-100, n 100-200, n 200-400, mean distance of flashes within 400 km or -1]."""
    d = distances(np.asarray(lat, float), np.asarray(lon, float), cfg)
    out, lo = [], 0
    for hi in RINGS:
        out.append(int(((d >= lo) & (d < hi)).sum()))
        lo = hi
    near = d[d < RINGS[-1]]
    out.append(round(float(near.mean()), 1) if len(near) else -1)
    return out


def hour_keys(hour, session):
    prefix = f"GLM-L2-LCFA/{hour:%Y}/{hour.timetuple().tm_yday:03d}/{hour:%H}/"
    for attempt in range(3):
        try:
            r = session.get(bucket(hour) + "/", params={"list-type": "2", "prefix": prefix}, timeout=30)
            r.raise_for_status()
            return [c.find(S3_NS + "Key").text for c in ET.fromstring(r.content).findall(S3_NS + "Contents")]
        except (requests.RequestException, ET.ParseError):
            if attempt == 2:
                return []


def fetch_hour(hour, session):
    """The file closest to each 10-minute mark of this hour, downloaded."""
    timed = [(file_start(k), k) for k in hour_keys(hour, session)]
    timed = [(t, k) for t, k in timed if t]
    out = []
    for m in range(0, 60, STEP_MIN):
        mark = hour + timedelta(minutes=m)
        best = min(timed, key=lambda x: abs((x[0] - mark).total_seconds()), default=None)
        if not best or abs((best[0] - mark).total_seconds()) > 120:
            continue
        try:
            r = session.get(f"{bucket(hour)}/{best[1]}", timeout=60)
            r.raise_for_status()
            out.append((mark, r.content))
        except requests.RequestException:
            pass
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=(date.today() - timedelta(days=1)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--update", action="store_true", help="keep the saved history and only add newer hours")
    args = ap.parse_args(argv)
    saved = args.out / "glm_dense.json.gz"
    out = json.loads(gzip.decompress(saved.read_bytes())) if args.update and saved.exists() else {}
    if out:
        args.start = (datetime.fromisoformat(max(out)) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:00")
    cfg = Config()
    s = requests.Session()
    s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=48))
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc, minute=0)
    end = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc)
    hours = []
    while start < end:
        hours.append(start)
        start += timedelta(hours=1)

    def batches():
        with ThreadPoolExecutor(max_workers=32) as pool:
            for j in range(0, len(hours), 200):
                yield from pool.map(lambda h: fetch_hour(h, s), hours[j:j + 200])

    for i, samples in enumerate(batches()):
        for mark, blob in samples:
            try:
                lat, lon = read_flashes(blob)       # netCDF stays on this one thread
            except Exception:
                continue
            out[mark.strftime("%Y-%m-%dT%H:%M")] = ring_counts(lat, lon, cfg)
        if i % 1000 == 0:
            print(f"{hours[i]:%Y-%m-%d}: {len(out)} samples", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    saved.write_bytes(gzip.compress(json.dumps(out, sort_keys=True).encode()))
    print(f"saved {len(out)} samples from {len(hours)} hours")


if __name__ == "__main__":
    main()
