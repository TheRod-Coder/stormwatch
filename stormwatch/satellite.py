"""Storms forming: GOES-19 infrared cloud tops (band 13), from NOAA's open data on AWS.

Growing thunderstorms push their tops up fast, and the tops get colder. Comparing the latest full-disk
image with the one 30 minutes earlier shows tops that cooled sharply, often 30 to 60 minutes before the
first lightning. Simple version: no cloud motion correction. Images are about 23 MB each, every 10 minutes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import requests

from .geo import bearing_deg, compass, distance_km
from .lightning import BUCKET, file_start, list_keys

PRODUCT = "ABI-L2-CMIPF"


def list_band13(hour, session):
    return [k for k in list_keys(hour, session, product=PRODUCT) if "-M6C13_" in k or "-M7C13_" in k]


def scan_to_latlon(x, y, proj):
    """GOES fixed grid scan angles (radians) to latitude/longitude (degrees). NaN off the Earth's disk."""
    req, rpol = proj["semi_major_axis"], proj["semi_minor_axis"]
    H = proj["perspective_point_height"] + req
    lon0 = np.radians(proj["longitude_of_projection_origin"])
    sx, cx, sy, cy = np.sin(x), np.cos(x), np.sin(y), np.cos(y)
    a = sx ** 2 + cx ** 2 * (cy ** 2 + (req ** 2 / rpol ** 2) * sy ** 2)
    b = -2 * H * cx * cy
    c = H ** 2 - req ** 2
    disc = b ** 2 - 4 * a * c
    with np.errstate(invalid="ignore"):
        rs = (-b - np.sqrt(disc)) / (2 * a)
        s1, s2, s3 = rs * cx * cy, -rs * sx, rs * cx * sy
        lat = np.degrees(np.arctan((req ** 2 / rpol ** 2) * s3 / np.sqrt((H - s1) ** 2 + s2 ** 2)))
        lon = np.degrees(lon0 - np.arctan(s2 / (H - s1)))
    lat[disc < 0] = np.nan
    lon[disc < 0] = np.nan
    return lat, lon


def read_box(content, cfg):
    """Brightness temperatures (K) and lat/lon for a box around home, from one band-13 file."""
    import netCDF4
    box = cfg.satellite_box_deg
    with netCDF4.Dataset("abi", memory=content) as d:
        p = d.variables["goes_imager_projection"]
        proj = {k: float(getattr(p, k)) for k in ("semi_major_axis", "semi_minor_axis",
                                                  "perspective_point_height", "longitude_of_projection_origin")}
        x = np.asarray(d.variables["x"][:], dtype=float)
        y = np.asarray(d.variables["y"][:], dtype=float)
        # Find the box on a coarse grid first, then read only that part at full resolution.
        step = 16
        xs, ys = np.meshgrid(x[::step], y[::step])
        lat, lon = scan_to_latlon(xs, ys, proj)
        inside = (np.abs(lat - cfg.lat) <= box) & (np.abs(lon - cfg.lon) <= box * 1.2)
        rows, cols = np.where(inside)
        if rows.size == 0:
            raise RuntimeError("home is outside the satellite image")
        r0, r1 = max(rows.min() * step - step, 0), min(rows.max() * step + step, len(y))
        c0, c1 = max(cols.min() * step - step, 0), min(cols.max() * step + step, len(x))
        bt = np.ma.filled(d.variables["CMI"][r0:r1, c0:c1].astype(float), np.nan)
        lat, lon = scan_to_latlon(*np.meshgrid(x[c0:c1], y[r0:r1]), proj)
    return bt, lat, lon


def growing_storms(bt_now, bt_before, lat, lon, cfg):
    """Groups of pixels whose tops are cold and cooled sharply."""
    cooling = bt_now - bt_before
    # Growing towers were already cloud 30 min earlier (cumulus, not clear sky). A cold anvil sliding over
    # clear ground would also "cool" by 40 K or more, so clear-sky starts are left out.
    mask = ((bt_now <= cfg.satellite_cold_k) & (cooling <= -cfg.satellite_cooling_k)
            & (bt_before <= cfg.satellite_was_cloud_k) & (bt_before > cfg.satellite_cold_k))
    if not mask.any():
        return []
    size = cfg.satellite_cell_deg
    cells = {}
    for a, b, c, t in zip(lat[mask], lon[mask], cooling[mask], bt_now[mask]):
        cells.setdefault((int(np.floor(a / size)), int(np.floor(b / size))), []).append((a, b, c, t))
    out = []
    for pts in cells.values():
        if len(pts) < cfg.satellite_min_pixels:
            continue
        a = float(np.mean([p[0] for p in pts]))
        b = float(np.mean([p[1] for p in pts]))
        dist = distance_km(cfg.lat, cfg.lon, a, b)
        if dist > cfg.watch_radius_km:
            continue
        out.append({"lat": round(a, 2), "lon": round(b, 2), "pixels": len(pts), "distance_km": round(dist),
                    "direction": compass(bearing_deg(cfg.lat, cfg.lon, a, b)),
                    "coldest_c": round(min(p[3] for p in pts) - 273.15),
                    "cooling_k": round(min(p[2] for p in pts))})
    return sorted(out, key=lambda s: s["distance_km"])


def fetch_satellite(cfg, session=None, now=None):
    s = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    keys = []
    for h in range(2, -1, -1):
        hour = (now - timedelta(hours=h)).replace(minute=0, second=0, microsecond=0)
        keys += list_band13(hour, s)
    keys = sorted(keys, key=file_start)
    if len(keys) < 2:
        raise RuntimeError("not enough satellite images yet")
    latest = keys[-1]
    target = file_start(latest) - timedelta(minutes=cfg.satellite_minutes_apart)
    before = min(keys[:-1], key=lambda k: abs((file_start(k) - target).total_seconds()))

    def get(k):
        r = s.get(f"{BUCKET}/{k}", timeout=120)
        r.raise_for_status()
        return r.content
    with ThreadPoolExecutor(max_workers=2) as pool:
        blobs = list(pool.map(get, [latest, before]))
    bt_now, lat, lon = read_box(blobs[0], cfg)
    bt_before, _, _ = read_box(blobs[1], cfg)
    return {"image_time": file_start(latest).isoformat(),
            "minutes_apart": round((file_start(latest) - file_start(before)).total_seconds() / 60),
            "storms": growing_storms(bt_now, bt_before, lat, lon, cfg)}
