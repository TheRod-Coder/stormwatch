"""Layer 3: storms on their way, from GOES-19 satellite lightning (NOAA open data on AWS)."""
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import requests

from .geo import bearing_deg, compass, distance_km
from .steering import fetch_winds, steer

BUCKET = "https://noaa-goes19.s3.amazonaws.com"
S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
START_RE = re.compile(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})")


def file_start(key):
    m = START_RE.search(key)
    if not m:
        return None
    y, doy, h, mi, s = (int(x) for x in m.groups())
    return datetime(y, 1, 1, h, mi, s, tzinfo=timezone.utc) + timedelta(days=doy - 1)


def list_keys(hour, session, product="GLM-L2-LCFA"):
    prefix = f"{product}/{hour:%Y}/{hour.timetuple().tm_yday:03d}/{hour:%H}/"
    keys, token = [], None
    while True:
        params = {"list-type": "2", "prefix": prefix}
        if token:
            params["continuation-token"] = token
        r = session.get(BUCKET + "/", params=params, timeout=20)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        keys += [c.find(S3_NS + "Key").text for c in root.findall(S3_NS + "Contents")]
        token_el = root.find(S3_NS + "NextContinuationToken")
        if token_el is None:
            return keys
        token = token_el.text


def download(key, session):
    r = session.get(f"{BUCKET}/{key}", timeout=30)
    r.raise_for_status()
    return r.content


def read_flashes(content):
    """Parse one GLM file. HDF5 is not thread-safe, so this runs on one thread only."""
    import netCDF4
    with netCDF4.Dataset("glm", memory=content) as d:
        lat = np.asarray(d.variables["flash_lat"][:], dtype=float)
        lon = np.asarray(d.variables["flash_lon"][:], dtype=float)
        q = np.asarray(d.variables["flash_quality_flag"][:])
    good = q == 0
    return lat[good], lon[good]


def fetch_window(start, end, cfg, session, with_times=False):
    """All good-quality flashes within the watch radius between start and end (UTC).
    with_times: also return each flash's time (its file's start, 20 s resolution)."""
    hours = {start.replace(minute=0, second=0, microsecond=0)}
    hours.add(end.replace(minute=0, second=0, microsecond=0))
    keys = [k for h in sorted(hours) for k in list_keys(h, session)]
    keys = [k for k in keys if (t := file_start(k)) and start <= t < end]
    with ThreadPoolExecutor(max_workers=8) as pool:
        blobs = list(pool.map(lambda k: download(k, session), keys))
    parts = [read_flashes(b) for b in blobs]
    if not parts:
        return (np.empty(0), np.empty(0), 0) + ((np.empty(0),) if with_times else ())
    lat = np.concatenate([p[0] for p in parts])
    lon = np.concatenate([p[1] for p in parts])
    near = near_mask(lat, lon, cfg)
    if not with_times:
        return lat[near], lon[near], len(keys)
    stamps = np.concatenate([np.full(len(p[0]), file_start(k).timestamp()) for p, k in zip(parts, keys)])
    return lat[near], lon[near], len(keys), stamps[near]


def near_mask(lat, lon, cfg):
    p1, p2 = np.radians(cfg.lat), np.radians(lat)
    dp, dl = p2 - p1, np.radians(lon - cfg.lon)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a)) <= cfg.watch_radius_km


def clusters(lat, lon, cfg, with_members=False):
    """Group flashes into storms: touching grid cells form one storm.
    with_members: also return the (lat, lon) flashes of each storm, in the same order."""
    if len(lat) == 0:
        return ([], []) if with_members else []
    size = cfg.cluster_cell_deg
    cells = {}
    for i, (a, b) in enumerate(zip(lat, lon)):
        cells.setdefault((int(np.floor(a / size)), int(np.floor(b / size))), []).append(i)
    seen, out, flashes = set(), [], []
    for cell in cells:
        if cell in seen:
            continue
        stack, members = [cell], []
        seen.add(cell)
        while stack:
            c = stack.pop()
            members += cells[c]
            for da in (-1, 0, 1):
                for db in (-1, 0, 1):
                    n = (c[0] + da, c[1] + db)
                    if n in cells and n not in seen:
                        seen.add(n)
                        stack.append(n)
        if len(members) >= cfg.min_flashes_per_cluster:
            la, lo = lat[members], lon[members]
            d = [distance_km(cfg.lat, cfg.lon, x, y) for x, y in zip(la, lo)]
            out.append({"lat": float(la.mean()), "lon": float(lo.mean()),
                        "flashes": len(members), "nearest_km": float(min(d))})
            flashes.append((la, lo))
    return (out, flashes) if with_members else out


def track(recent, earlier, minutes_apart, cfg):
    """Match each recent storm to where it was earlier, and estimate when it reaches home."""
    max_move = cfg.max_storm_speed_kmh * minutes_apart / 60
    result = []
    for s in recent:
        dist = distance_km(cfg.lat, cfg.lon, s["lat"], s["lon"])
        storm = dict(s, distance_km=dist,
                     direction=bearing_deg(cfg.lat, cfg.lon, s["lat"], s["lon"]),
                     speed_kmh=None, closing_kmh=None, eta_hours=None)
        best = min(earlier, key=lambda e: distance_km(e["lat"], e["lon"], s["lat"], s["lon"]), default=None)
        if best is not None:
            moved = distance_km(best["lat"], best["lon"], s["lat"], s["lon"])
            if moved <= max_move:
                hours = minutes_apart / 60
                was = distance_km(cfg.lat, cfg.lon, best["lat"], best["lon"])
                storm["speed_kmh"] = moved / hours
                storm["closing_kmh"] = (was - dist) / hours
                if storm["closing_kmh"] > 5:
                    edge = max(s["nearest_km"] - cfg.overhead_km, 0)
                    storm["eta_hours"] = edge / storm["closing_kmh"]
        result.append(storm)
    return sorted(result, key=lambda x: x["nearest_km"])


def fetch_lightning(cfg, now=None, session=None):
    s = session or requests.Session()
    # Files appear on AWS about 30 seconds after they end.
    now = now or datetime.now(timezone.utc) - timedelta(seconds=40)
    # One read of the last strike_minutes: the newest recent_minutes make the storms, all of it the strike map.
    a_lat, a_lon, r_files, a_t = fetch_window(now - timedelta(minutes=cfg.strike_minutes), now, cfg, s,
                                              with_times=True)
    age = (now.timestamp() - a_t) / 60
    recent = age <= cfg.recent_minutes
    r_lat, r_lon = a_lat[recent], a_lon[recent]
    e0, e1 = cfg.earlier_minutes
    e_lat, e_lon, e_files = fetch_window(now - timedelta(minutes=e1), now - timedelta(minutes=e0), cfg, s)
    minutes_apart = (e0 + e1) / 2 - cfg.recent_minutes / 2
    recent_storms, members = clusters(r_lat, r_lon, cfg, with_members=True)
    order = sorted(range(len(recent_storms)), key=lambda i: recent_storms[i]["nearest_km"])      # as track() sorts
    storms = track([recent_storms[i] for i in order], clusters(e_lat, e_lon, cfg), minutes_apart, cfg)
    path, path_error = None, None
    if storms:
        try:
            path = steer(storms, [members[i] for i in order], e_lat, e_lon, minutes_apart / 60, fetch_winds(now, s), cfg)
        except Exception as e:           # without winds, the tracker above and the plain growth rule still work
            path_error = e
    return {"as_of": now, "files": r_files + e_files, "recent_flashes": int(len(r_lat)), "storms": storms,
            "growth": growth(r_lat, r_lon, e_lat, e_lon, cfg), "path": path, "path_error": path_error,
            **predictor_lightning(a_lat, a_lon, r_files, now, cfg, s),
            **strike_summary(a_lat, a_lon, age, cfg)}


def growth(r_lat, r_lon, e_lat, e_lon, cfg):
    """Flashes within cfg.growth_rings km now (last recent_minutes) and 40-50 minutes ago.
    Replaying Nov 20 to Dec 20 2026 (results/tracker.md), 'more lightning close by than 40 minutes ago' foretold
    lightning at home better than the storm tracker's arrival time, which jumps when cells grow or die."""
    def counts(lat, lon):
        d = np.array([distance_km(cfg.lat, cfg.lon, a, b) for a, b in zip(lat, lon)])
        return [int((d < km).sum()) for km in cfg.growth_rings]
    return {"km": list(cfg.growth_rings), "now": counts(r_lat, r_lon), "before": counts(e_lat, e_lon)}


def predictor_lightning(lat, lon, files, now, cfg, session):
    """Lightning counted the way the predictor learned it (glm_dense.py): rings per 20-second file over the
    last 30 minutes, and six single files 40 to 90 minutes ago."""
    from .glm_dense import ring_counts
    from .predictor import summarise_samples
    out = {"glm_recent": None, "glm_earlier": None}
    if files:
        c = ring_counts(lat, lon, cfg)
        out["glm_recent"] = {"rings": [n / files for n in c[:4]], "mean_km": c[4] if c[4] >= 0 else None}
    try:
        marks = [now - timedelta(minutes=m) for m in range(40, 91, 10)]
        hours = {m.replace(minute=0, second=0, microsecond=0) for m in marks}
        keys = [(file_start(k), k) for h in sorted(hours) for k in list_keys(h, session)]
        keys = [x for x in keys if x[0]]
        picked = {min(keys, key=lambda x: abs((x[0] - m).total_seconds()))[1] for m in marks} if keys else set()
        with ThreadPoolExecutor(max_workers=6) as pool:
            blobs = list(pool.map(lambda k: download(k, session), sorted(picked)))
        samples = [ring_counts(*read_flashes(b), cfg) for b in blobs]
        out["glm_earlier"] = summarise_samples(samples)
    except (requests.RequestException, ET.ParseError):
        pass
    return out


def strike_summary(lat, lon, age, cfg):
    """Strikes for the map (about 1 km precision, newest kept when there are many) and the closest one."""
    if len(lat) == 0:
        return {"strikes": [], "nearest_strike": None, "strike_count": 0}
    order = np.argsort(age)[:cfg.max_strikes]
    strikes = [[round(float(lat[i]), 2), round(float(lon[i]), 2), round(float(age[i]), 1)] for i in order]
    d = [distance_km(cfg.lat, cfg.lon, float(a), float(b)) for a, b in zip(lat, lon)]
    i = int(np.argmin(d))
    return {"strikes": strikes, "strike_count": int(len(lat)),
            "nearest_strike": {"km": round(d[i]), "direction": compass(bearing_deg(cfg.lat, cfg.lon, lat[i], lon[i])),
                               "minutes_ago": round(float(age[i]))}}
