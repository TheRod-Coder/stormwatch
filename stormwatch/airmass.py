"""How ready is the air for a storm? Moisture and instability measured by the GOES satellite (NOAA open data on AWS).

Two small full-disk products, every 10 minutes, no key: DSIF (storm energy and instability indices) and TPWF
(total water in the air). They only see where the sky is clear, so the share of clear sky is kept too. Read in two areas: within
150 km of home, and up to 500 km to the west, where most storms come from.

In the 2023-2026 replay (each year predicted by a model trained on the others) this lifted the predictor's Brier
skill for the next 12 hours from 0.41 to 0.45. See results/predictor.md for the current test.

History for training: python -m stormwatch.airmass --out results [--update]"""
import argparse
import gzip
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from .config import Config
from .glm_history import bucket
from .lightning import file_start
from .satellite import scan_to_latlon

FIELDS = {"DSIF": ("CAPE", "LI", "KI", "TT"), "TPWF": ("TPW",)}
NEAR_KM, UP_KM = 150, 500
ARRIVAL = timedelta(minutes=25)      # training only uses scans started at least this long before the forecast time
FRESH = timedelta(minutes=90)        # live: older scans than this don't count
_masks = {}


def list_files(product, hour, session):
    import re
    r = session.get(bucket(hour) + "/", timeout=30, params={
        "list-type": "2", "prefix": f"ABI-L2-{product}/{hour:%Y/%j/%H}/"})
    r.raise_for_status()
    return sorted((file_start(k), k) for k in re.findall(r"<Key>([^<]+)</Key>", r.text) if file_start(k))


def newest(product, before, session):
    """(start, url) of the newest file whose scan started by `before`, looking back two hours at most."""
    for back in (0, 1):
        hour = before.replace(minute=0, second=0, microsecond=0) - timedelta(hours=back)
        files = [(t, k) for t, k in list_files(product, hour, session) if t <= before]
        if files:
            return files[-1][0], f"{bucket(hour)}/{files[-1][1]}"
    return None


def area_masks(d, cfg):
    """Which pixels are near home, and which are upstream (west)."""
    p = d.variables["goes_imager_projection"]
    proj = {k: float(getattr(p, k)) for k in ("semi_major_axis", "semi_minor_axis", "perspective_point_height",
                                              "longitude_of_projection_origin")}
    key = (cfg.lat, cfg.lon, proj["longitude_of_projection_origin"], len(d.variables["x"]), float(d.variables["x"][0]))
    if key not in _masks:
        x, y = np.meshgrid(np.asarray(d.variables["x"][:], float), np.asarray(d.variables["y"][:], float))
        lat, lon = scan_to_latlon(x, y, proj)
        with np.errstate(invalid="ignore"):
            km = np.hypot((lat - cfg.lat) * 111.2, (lon - cfg.lon) * 111.2 * math.cos(math.radians(cfg.lat)))
            _masks[key] = {"near": km < NEAR_KM, "up": (km < UP_KM) & (lon < cfg.lon - 0.5)}
    return _masks[key]


def read_fields(content, names, cfg):
    """The stormy end (90th percentile; 10th for the lifted index, where low is stormy) of each field per area."""
    import netCDF4
    out = {}
    with netCDF4.Dataset("air", memory=content) as d:
        for area, mask in area_masks(d, cfg).items():
            for n in names:
                v = d.variables[n][:]
                good = mask & ~np.ma.getmaskarray(v)
                out[f"clear_{area}"] = round(float(good.sum() / mask.sum()), 2)
                if good.sum() >= max(5, 0.03 * mask.sum()):
                    out[f"{n}_{area}"] = round(float(np.percentile(np.ma.getdata(v)[good], 10 if n == "LI" else 90)), 2)
    return out


def air_features(air):
    """Predictor inputs, each about 0 to 1. 0 means "couldn't see" (cloud), which clear_* explains."""
    scale = {"CAPE": lambda v: 0.05 + math.log1p(max(v, 0)) / 9, "LI": lambda v: min(max(20 - v, 0.5), 32) / 32,
             "KI": lambda v: min(max(v + 40, 1), 90) / 90, "TT": lambda v: min(max(v, 1), 70) / 70,
             "TPW": lambda v: min(max(v, 1), 70) / 70}
    f = {}
    for area in ("near", "up"):
        f[f"air_clear_{area}"] = air.get(f"clear_{area}", 0.0)
        for names in FIELDS.values():
            for n in names:
                v = air.get(f"{n}_{area}")
                f[f"air_{n.lower()}_{area}"] = scale[n](v) if v is not None else 0.0
    return f


def read_at(before, cfg, session):
    """Both products from the newest scans started by `before`, or None if either is missing."""
    out, first = {}, None
    for product, names in FIELDS.items():
        found = newest(product, before, session)
        if not found:
            return None
        r = session.get(found[1], timeout=60)
        r.raise_for_status()
        out.update(read_fields(r.content, names, cfg))
        first = min(first or found[0], found[0])
    return {"at": first.isoformat(), **out}


def fetch_airmass(cfg, session=None, now=None):
    now = now or datetime.now(timezone.utc)
    air = read_at(now, cfg, session or requests.Session())
    if not air or now - datetime.fromisoformat(air["at"]) > FRESH:
        raise RuntimeError("no recent satellite scan")
    return air


# ---- history for training ----

def main(argv=None):
    ap = argparse.ArgumentParser(description="Satellite moisture and instability every 3 hours since 2023")
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=(date.today() - timedelta(days=1)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--update", action="store_true", help="keep the saved history and only add newer times")
    args = ap.parse_args(argv)
    path = args.out / "airmass.json.gz"
    saved = json.loads(gzip.decompress(path.read_bytes())) if args.update and path.exists() else {}
    cfg, s = Config(), requests.Session()
    cfg.lat, cfg.lon = round(cfg.lat, 1), round(cfg.lon, 1)
    s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=16))
    t = datetime.fromisoformat(max(saved)).replace(tzinfo=timezone.utc) + timedelta(hours=3) if saved else \
        datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    end, todo = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc), []
    while t < end:
        todo.append(t)
        t += timedelta(hours=3)

    def download(t0):
        try:
            found = [newest(p, t0 - ARRIVAL, s) for p in FIELDS]
            return [s.get(f[1], timeout=60).content for f in found] if all(found) else None
        except requests.RequestException:
            return None

    with ThreadPoolExecutor(8) as pool:          # download in threads, read one at a time (netCDF is not thread-safe)
        for i in range(0, len(todo), 200):
            batch = todo[i:i + 200]
            for t0, blobs in zip(batch, pool.map(download, batch)):
                if not blobs:
                    continue
                air = {}
                try:
                    for blob, names in zip(blobs, FIELDS.values()):
                        air.update(read_fields(blob, names, cfg))
                except Exception as e:           # a damaged file costs one moment, not the whole history
                    print(f"{t0:%Y-%m-%d %H}Z skipped: {type(e).__name__}")
                    continue
                saved[t0.strftime("%Y-%m-%dT%H:%M")] = air
            print(f"{batch[-1]:%Y-%m-%d}: {len(saved)} moments", flush=True)
    path.write_bytes(gzip.compress(json.dumps(saved, sort_keys=True).encode()))


if __name__ == "__main__":
    main()
