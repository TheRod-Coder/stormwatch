"""Rain from Google's WeatherNext 3, an AI weather model (64 versions of each forecast, about 10 km, a new run every hour).

Read from Google Earth Engine with a free non-commercial project (EARTH_ENGINE_KEY: a service account's JSON key). A run
arrives 7.5 to 8.2 hours after its start. It has no storm energy or lightning, only ordinary weather; rain is what helps.
In the 2024-2026 replay (each year predicted by a model trained on the others) it cut the predictor's false alarms at 70%
of storms caught from 38% to about 25% for tomorrow, and from 34% to 27% for the next 12 hours.

Google's terms (https://storage.googleapis.com/weathernext-public/terms-of-use.pdf): forecasts for hours that are still to
come may only be shared inside something new that they can't be read back from. So Stormwatch publishes its own storm chance
and never these numbers: they stay out of status.json, except as a sealed (encrypted) copy that saves asking Google again
every 5 minutes. Forecasts for hours that have passed are CC BY 4.0, so the training history is public.

History for training: python -m stormwatch.weathernext --out results [--update]"""
import argparse
import base64
import gzip
import hashlib
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config

COLLECTION = "projects/gcp-public-data-weathernext/assets/weathernext_3_0_0_0p1deg"
PREFIX = "wn3_"
SOURCES = {"total": "total_precipitation_1hr", "imerg": "imerg_tp_1hr", "experimental": "experimental_tp_1hr"}
KINDS = ("mean", "p90")                      # the average of the 64 versions, and the wettest tenth
BANDS = [f"{band}_{kind}" for band in SOURCES.values() for kind in KINDS]
AREA = {"home": (0.0, 0.0), "n": (0.45, 0.0), "s": (-0.45, 0.0), "e": (0.0, 0.55), "w": (0.0, -0.55)}     # about 50 km
SCALE_M = 11132                              # the model's own 0.1 degree grid
HOURS = {"next12": range(1, 13), "tomorrow": range(13, 37)}      # hours after the moment of the forecast
HISTORY_AGE = 9                              # hours: in training, the newest run that was surely out
READY = timedelta(hours=7, minutes=20)       # live: no run is out sooner than this after its start
MAX_GAPS = 2                                 # about 2 in 100 past runs lack an hour or two
LAST_LEAD = 48                               # hours ahead that every run covers
FIRST_DAY = datetime(2024, 1, 1, tzinfo=timezone.utc)
DEADLINE_MS = 30_000


def connect(key):
    import ee
    creds = ee.ServiceAccountCredentials(None, key_data=key)
    ee.Initialize(creds, project=json.loads(key)["project_id"])
    ee.data.setDeadline(DEADLINE_MS)
    return ee


def read_run(ee, run, first, last, lat, lon):
    """{point: {lead hour: [the six rain numbers, metres]}} of one run, or {} if it isn't there."""
    pts = {n: (lat + a, lon + b) for n, (a, b) in AREA.items()}
    images = (ee.ImageCollection(COLLECTION)
              .filterDate(f"{run:%Y-%m-%dT%H:%M:%S}", f"{run + timedelta(minutes=1):%Y-%m-%dT%H:%M:%S}")
              .filter(ee.Filter.And(ee.Filter.gte("forecast_hour", first), ee.Filter.lte("forecast_hour", last)))
              .select(BANDS))
    try:
        # One table for all points and hours: about five times less work for Google than asking point by point.
        table = images.getRegion(ee.Geometry.MultiPoint([[b, a] for a, b in pts.values()]), SCALE_M).getInfo()
    except ee.EEException as e:
        if "no bands" in str(e).lower() or "empty" in str(e).lower():      # what an absent run answers
            return {}
        raise
    return parse_table(table, run, pts)


def parse_table(table, run, pts):
    out = {n: {} for n in pts}
    for row in table[1:]:
        g = dict(zip(table[0], row))
        start, valid = (datetime.strptime(x, "%Y%m%d%H%M").replace(tzinfo=timezone.utc) for x in g["id"].split("_")[:2])
        if start != run:
            continue
        near = min(pts, key=lambda n: (pts[n][0] - g["latitude"]) ** 2 + (pts[n][1] - g["longitude"]) ** 2)
        out[near][round((valid - start).total_seconds() / 3600)] = [
            None if g[b] is None else float(f"{g[b]:.5g}") for b in BANDS]
    return out if any(out.values()) else {}


def rain_inputs(points, offset):
    """Predictor inputs per question, or None if more than a few hours are missing (a run that is still arriving).
    points: read_run's answer. offset: the lead hour that is the moment of the forecast."""
    mm = lambda x: math.log1p(max(x, 0.0)) / 3
    out = {}
    for question, hours in HOURS.items():
        f = {}
        for i, band in enumerate(BANDS):
            v = {n: [x[i] * 1000 for h in hours if (x := points[n].get(offset + h)) and x[i] is not None] for n in AREA}
            if min(len(x) for x in v.values()) < len(hours) - MAX_GAPS:
                return None
            name = f"{PREFIX}{list(SOURCES)[i // len(KINDS)]}_{KINDS[i % len(KINDS)]}"
            f[f"{name}_sum"], f[f"{name}_peak"] = mm(sum(v["home"])), mm(max(v["home"]))
            f[f"{name}_area"] = mm(max(max(x) for x in v.values()))
        out[question] = f
    return out


# ---- live ----

def _cipher(key):
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"stormwatch-weathernext:" + key.encode()).digest()))


def seal(points, key):
    return _cipher(key).encrypt(gzip.compress(json.dumps(points).encode())).decode()


def unseal(block, key):
    """The saved copy's numbers, or None if it can't be read (a new key, for example)."""
    from cryptography.fernet import InvalidToken
    try:
        points = json.loads(gzip.decompress(_cipher(key).decrypt(block["sealed"].encode())))
    except (InvalidToken, KeyError, TypeError, OSError, ValueError):
        return None
    return {n: {int(h): x for h, x in hours.items()} for n, hours in points.items()}


def live_inputs(run, points, now):
    hour = now.replace(minute=0, second=0, microsecond=0)
    return rain_inputs(points, round((hour - run).total_seconds() / 3600)) if points else None


def fetch_weathernext(cfg, now=None, previous=None, key=None, read=None):
    """{"block": what may be saved in public, "inputs": the predictor's private inputs}, or None without a key.
    previous: the last block. It is reused until a newer run is due, and stands in when Google doesn't answer."""
    key = key or os.environ.get("EARTH_ENGINE_KEY")
    if not key:
        return None
    now = now or datetime.now(timezone.utc)
    newest = (now - READY).replace(minute=0, second=0, microsecond=0)
    old_run = datetime.fromisoformat(previous["run"]) if previous and previous.get("sealed") else None
    old_inputs = live_inputs(old_run, unseal(previous, key), now) if old_run else None
    old = {"block": previous, "inputs": old_inputs} if old_inputs else None
    if old and old_run >= newest:
        return old
    try:
        if read is None:
            ee = connect(key)
            read = lambda run: read_run(ee, run, 1, LAST_LEAD, cfg.lat, cfg.lon)
        for back in range(5):
            run = newest - timedelta(hours=back)
            if old and run <= old_run:
                return old
            points = read(run)
            inputs = live_inputs(run, points, now)
            if inputs:                       # a run that is still arriving lacks hours and is passed over
                return {"block": {"run": run.isoformat(), "sealed": seal(points, key)}, "inputs": inputs}
    except Exception:
        if old:
            return old
        raise RuntimeError("Google Earth Engine did not answer") from None      # its own message can quote the project
    if old:
        return old
    raise RuntimeError("no complete run")


# ---- history for training ----

def main(argv=None):
    ap = argparse.ArgumentParser(description="WeatherNext 3 rain inputs for every past moment the predictor learns from")
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--update", action="store_true", help="keep the saved history and only add what is newer")
    args = ap.parse_args(argv)
    path = args.out / "weathernext.json.gz"
    saved = json.loads(gzip.decompress(path.read_bytes())) if args.update and path.exists() else {}
    key = os.environ.get("EARTH_ENGINE_KEY")
    if not key:
        print("no EARTH_ENGINE_KEY: history left as it is")
        return
    ee, cfg = connect(key), Config()
    lat, lon = round(cfg.lat, 1), round(cfg.lon, 1)
    t = datetime.fromisoformat(max(saved)).replace(tzinfo=timezone.utc) + timedelta(hours=3) if saved else FIRST_DAY
    stop, moments = datetime.now(timezone.utc) - timedelta(hours=38), []     # every hour in it has passed: CC BY 4.0
    while t < stop:
        moments.append(t)
        t += timedelta(hours=3)

    def one(t0):
        for attempt in range(5):
            try:
                run = t0 - timedelta(hours=HISTORY_AGE)
                return t0, rain_inputs(read_run(ee, run, HISTORY_AGE + 1, HISTORY_AGE + 36, lat, lon), HISTORY_AGE)
            except Exception:
                time.sleep(5 * 2 ** attempt)
        return t0, None

    with ThreadPoolExecutor(20) as pool:
        for i, (t0, f) in enumerate(pool.map(one, moments)):
            if f:
                saved[f"{t0:%Y-%m-%dT%H:%M}"] = {q: {n: round(x, 4) for n, x in v.items()} for q, v in f.items()}
            if i % 500 == 0:
                print(f"{t0:%Y-%m-%d}: {len(saved)} moments", flush=True)
    path.write_bytes(gzip.compress(json.dumps(saved, sort_keys=True).encode()))
    print(f"saved {len(saved)} moments, {len(moments)} asked for")


if __name__ == "__main__":
    main()
