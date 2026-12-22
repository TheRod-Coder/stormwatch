"""Rain from Argentina's 4 km weather model (SMN WRF), free on AWS without a key (CC BY 2.5 AR, credit SMN).

The global models see Montevideo in boxes of 10 to 25 km; this one uses 4 km, fine enough to draw single storms, and
its map covers all of Uruguay. It has hourly rain but no storm energy or lightning. A run arrives about 2 h 45 min
after its start; the 00 and 12 UTC runs are used because the archive back to 2022 is most complete for them.

In the 2023-2026 replay, "10 mm in an hour somewhere within 50 km" beat ECMWF, GFS and ICON on their own for the
next 12 hours, and it improved the predictor. See results/predictor.md for the current test.

Only the rain field is read, through range requests (about 2 MB of each 37 MB file).
History for training: python -m stormwatch.smn_wrf --out results [--update]"""
import argparse
import gzip
import io
import json
import math
import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from .config import Config

URL = "https://smn-ar-wrf.s3.amazonaws.com/DATA/WRF/DET/{run:%Y/%m/%d/%H}/WRFDETAR_01H_{run:%Y%m%d}_{run:%H}_{lead:03d}.nc"
READY_H = 3                    # hours after its start when a run is complete
HOURS = 12                     # the predictor's "next 12 hours"
LEADS = range(4, 25)           # what training needs: forecasts made 3 to 12 h after the run started
LIVE_LEADS = range(4, 31)      # a few more, in case the next run is late
RINGS = (20, 50, 100)          # km
MIN_HOURS = 11                 # of the 12: fewer is not a fair answer
WORKERS = 6
_session, _rings = None, {}


class Missing(Exception):
    """The file isn't there."""


class RangeFile(io.RawIOBase):
    """A read-only file over HTTP range requests, so h5py fetches only what it needs."""

    def __init__(self, url, session):
        self.url, self.session, self.pos, self.parts = url, session, 0, []
        r = self._get(0, 65535)
        self.size = int(r.headers["Content-Range"].rsplit("/", 1)[1])

    def _get(self, a, b):
        r = self.session.get(self.url, headers={"Range": f"bytes={a}-{b}"}, timeout=60)
        if r.status_code in (403, 404):
            raise Missing(self.url)
        r.raise_for_status()
        if r.status_code != 206:
            raise OSError("no range support")
        self.parts.append((a, r.content))
        return r

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = offset + (0 if whence == 0 else self.pos if whence == 1 else self.size)
        return self.pos

    def readinto(self, buf):
        n = min(len(buf), self.size - self.pos)
        if n <= 0:
            return 0
        part = next(((a, d) for a, d in self.parts if a <= self.pos and self.pos + n <= a + len(d)), None)
        if part is None:
            self._get(self.pos, min(self.size, self.pos + max(n, 32768)) - 1)
            part = self.parts[-1]
        a, d = part
        buf[:n] = d[self.pos - a:self.pos - a + n]
        self.pos += n
        return n


def ring_rain(rain, rings):
    """For each ring: highest rain in the hour, average, and share of points with 10 mm or more."""
    out = []
    for m in rings:
        p = rain[m]
        out += [round(float(np.nanmax(p)), 2), round(float(np.nanmean(p)), 3), round(float((p >= 10).mean()), 4)]
    return out


def read_hour(item):
    """(run, lead, lat, lon) -> nine numbers, or None if the file is missing or unreadable."""
    import h5py
    global _session
    _session = _session or requests.Session()
    run, lead, lat, lon = item
    for attempt in range(3):
        try:
            with h5py.File(RangeFile(URL.format(run=run, lead=lead), _session), "r") as f:
                key = (lat, lon, f["PP"].shape)
                if key not in _rings:
                    km = np.hypot((f["lat"][:] - lat) * 111.2,
                                  (f["lon"][:] - lon) * 111.2 * math.cos(math.radians(lat)))
                    _rings[key] = [km < r for r in RINGS]
                return ring_rain(f["PP"][0], _rings[key])
        except Missing:
            return None
        except (OSError, KeyError, requests.RequestException):
            time.sleep(1 + attempt)
    return None


def run_for(t0):
    """The newest 00 or 12 UTC run that is complete at t0."""
    t = t0 - timedelta(hours=READY_H)
    return t.replace(hour=t.hour // 12 * 12, minute=0, second=0, microsecond=0)


def rain_features(hours, run, t0):
    """Predictor inputs for the 12 hours after t0. hours: {lead: nine numbers}. None without enough hours."""
    first = int((t0 - run).total_seconds() // 3600) + 1
    v = [hours.get(h) for h in range(first, first + HOURS)]
    if sum(x is not None for x in v) < MIN_HOURS:
        return None
    soon = np.array([x for x in v[:6] if x], float)
    v = np.array([x for x in v if x], float)
    mm = lambda x: math.log1p(max(float(x), 0)) / 4
    f = {"smnwrf_soon": mm(soon[:, 3].max())}
    for i, r in enumerate(RINGS):
        f[f"smnwrf_max{r}"] = mm(v[:, 3 * i].max())
        f[f"smnwrf_rain{r}"] = mm(v[:, 3 * i + 1].sum())
        f[f"smnwrf_heavy{r}"] = float(v[:, 3 * i + 2].max())
    return f


def read_many(items, workers=WORKERS):
    """HDF5 reads one file at a time per process, so several processes keep this short."""
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        yield from pool.map(read_hour, items, chunksize=2)


def fetch_smn_wrf(cfg, now=None, previous=None, read=read_many):
    """previous: the last published block; reused until the next run is out (two downloads a day)."""
    now = now or datetime.now(timezone.utc)
    old = previous if previous and previous.get("hours") else None
    run = run_for(now)
    if old and old["run"] == run.isoformat():
        return old
    got = list(read([(run, h, cfg.lat, cfg.lon) for h in LIVE_LEADS]))
    if sum(x is not None for x in got) >= len(LIVE_LEADS) - 1:
        return {"run": run.isoformat(), "hours": {str(h): x for h, x in zip(LIVE_LEADS, got) if x}}
    if old:                    # the new run is late: the old one still covers the next hours, live_features checks
        return old
    raise RuntimeError("no complete run")


def live_features(block, now):
    if not block:
        return None
    return rain_features({int(h): x for h, x in block["hours"].items()}, datetime.fromisoformat(block["run"]), now)


# ---- history for training ----

def main(argv=None):
    ap = argparse.ArgumentParser(description="Hourly rain near Montevideo from every archived 00 and 12 UTC run")
    ap.add_argument("--start", default="2022-12-31")
    ap.add_argument("--end", default=(date.today() - timedelta(days=1)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--update", action="store_true", help="keep the saved history and only add newer runs")
    args = ap.parse_args(argv)
    path = args.out / "smn_wrf.json.gz"
    saved = json.loads(gzip.decompress(path.read_bytes())) if args.update and path.exists() else {}
    cfg = Config()
    lat, lon = round(cfg.lat, 1), round(cfg.lon, 1)
    run = datetime.fromisoformat(max(saved)).replace(tzinfo=timezone.utc) + timedelta(hours=12) if saved else \
        datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    end, items = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc), []
    while run < end:
        items += [(run, h, lat, lon) for h in LEADS]
        run += timedelta(hours=12)
    for i, (item, x) in enumerate(zip(items, read_many(items, workers=16))):
        if x:
            saved.setdefault(item[0].strftime("%Y-%m-%dT%H:%M"), {})[str(item[1])] = x
        if i % 2000 == 0:
            print(f"{item[0]:%Y-%m-%d}: {len(saved)} runs", flush=True)
    path.write_bytes(gzip.compress(json.dumps(saved, sort_keys=True).encode()))
    print(f"saved {len(saved)} runs")


if __name__ == "__main__":
    main()
