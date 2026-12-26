"""Where are the storms going? Steering winds plus a little of the lightning's own movement.

Storms are carried by the wind a few km up (850 to 300 hPa) and drift to the left of it in the southern hemisphere, as
new cells form on one side. Each storm's motion is a mix of that steering wind, the low-level wind, the sideways
drift and how the lightning moved over the last 40 minutes, with weights learned from 2023-2026 storms around
Montevideo. Every flash is then moved along that motion to see if and when it comes within 30 km of home.
Results: results/steering.md.

Winds: NOAA GFS on AWS (open data, no key), 1 degree grid, only the few fields needed (about 1 MB). If they can't be
read, lightning.py falls back to the tracker by lightning movement alone."""
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np
import requests

GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
LEVELS = ["10 m above ground", "925 mb", "850 mb", "700 mb", "600 mb", "500 mb", "400 mb", "300 mb", "250 mb"]
NORTH, SOUTH, WEST, EAST = -28, -42, -65, -47
KM_PER_DEG = 111.2
GRID = 0.08                      # degrees, for matching lightning patterns
MATCH = 0.3                      # least pattern match for the lightning's own movement to count
MAX_KMH = 110.0

# Weights for: lightning movement, steering wind, low-level wind, sideways drift; then a constant (east, north; km/h).
# Fitted on the next hour's movement of 60,000 storm snapshots. They include a factor of 1.3: a cautious fit
# makes storms too slow, and with 1.3 past arrival times came out right on average.
WITH_MOTION = (0.068, 0.622, 0.077, 0.220, 7.85, 1.23)
WINDS_ONLY = (0.0, 0.323, 0.277, 0.216, 2.59, -5.35)


def run_and_step(now, older=0):
    """The GFS run to use (at least 5 h old, so it is complete) and the 3-hourly step closest to now."""
    base = now.replace(minute=0, second=0, microsecond=0, hour=0)
    valid = base + timedelta(hours=3 * round((now - base).total_seconds() / 10800))
    run = valid - timedelta(hours=6.5)
    run = run.replace(hour=run.hour // 6 * 6, minute=0) - timedelta(hours=6 * older)
    return run, int((valid - run).total_seconds() // 3600)


def byte_ranges(index):
    """Where each needed wind field sits in the file, from its .idx listing."""
    rows = [x.split(":") for x in index.splitlines() if x.count(":") >= 5]
    where = {}
    for i, x in enumerate(rows[:-1]):
        if x[3] in ("UGRD", "VGRD") and x[4] in LEVELS:
            where[x[3], x[4]] = (int(x[1]), int(rows[i + 1][1]) - 1)
    return [where[v, lev] for v in ("UGRD", "VGRD") for lev in LEVELS]


def decode(message):
    """One GRIB field, cut to the area around the Río de la Plata (rows from north to south)."""
    import eccodes
    m = eccodes.codes_new_from_message(message)
    try:
        world = eccodes.codes_get_values(m).reshape(181, 360)          # from 90 N down, from 0 E eastwards
    finally:
        eccodes.codes_release(m)
    return world[90 - NORTH:90 - SOUTH + 1, 360 + WEST:360 + EAST + 1]


def fetch_winds(now, session):
    """Wind in km/h [east/north][level][lat][lon] around home at about this time."""
    for older in (0, 1):                 # if the newest run isn't there yet, the one before will do
        run, step = run_and_step(now, older)
        url = f"{GFS}/gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run:%H}z.pgrb2.1p00.f{step:03d}"
        r = session.get(url + ".idx", timeout=15)
        if r.status_code != 404 or older:
            break
    r.raise_for_status()

    def field(span):
        q = session.get(url, headers={"Range": f"bytes={span[0]}-{span[1]}"}, timeout=20)
        q.raise_for_status()
        return q.content
    with ThreadPoolExecutor(max_workers=6) as pool:
        blobs = list(pool.map(field, byte_ranges(r.text)))
    grid = np.array([decode(b) for b in blobs]) * 3.6
    return grid.reshape(2, len(LEVELS), *grid.shape[1:])


def wind_at(winds, lat, lon):
    """[east/north][level] at one point, interpolated."""
    y = min(max(NORTH - lat, 0), NORTH - SOUTH - 0.01)
    x = min(max(lon - WEST, 0), EAST - WEST - 0.01)
    i, j = int(y), int(x)
    a, b = y - i, x - j
    return (winds[:, :, i, j] * (1 - a) * (1 - b) + winds[:, :, i + 1, j] * a * (1 - b)
            + winds[:, :, i, j + 1] * (1 - a) * b + winds[:, :, i + 1, j + 1] * a * b)


def storm_motion(wind, seen):
    """Storm motion (east, north; km/h). seen: the lightning's own movement, or None when it can't be told."""
    steering = wind[:, 2:8].mean(1)                      # 850 to 300 hPa
    low = wind[:, 1:3].mean(1)                           # 925 and 850 hPa
    shear = wind[:, 5] - wind[:, 0]                      # surface to 500 hPa
    left = np.array([-shear[1], shear[0]])
    w = WINDS_ONLY if seen is None else WITH_MOTION
    own = np.zeros(2) if seen is None else np.asarray(seen, float)
    return w[0] * own + w[1] * steering + w[2] * low + w[3] * left + np.array(w[4:])


def smooth(a, sigma=1.5):
    r = int(4 * sigma + 0.5)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    for axis in (0, 1):
        pad = [(r, r) if ax == axis else (0, 0) for ax in (0, 1)]
        a = np.apply_along_axis(np.convolve, axis, np.pad(a, pad, mode="symmetric"), k, mode="valid")
    return a


def pattern(lat, lon, centre, half):
    kx = math.cos(math.radians(centre[0]))
    h = np.histogram2d(lat, lon, bins=int(2 * half / GRID),
                       range=[[centre[0] - half, centre[0] + half],
                              [centre[1] - half / kx, centre[1] + half / kx]])[0]
    return smooth(np.sqrt(h))


def lightning_motion(lat, lon, e_lat, e_lon, hours):
    """How the lightning pattern moved from `hours` ago (e_*) to this storm (lat, lon): the shift that matches best,
    as (east, north) in km/h, or None when the patterns don't match."""
    if len(e_lat) < 3:
        return None
    centre = lat.mean(), lon.mean()
    radius = np.percentile(np.hypot(lat - centre[0], (lon - centre[1]) * 0.82), 90)
    half = min(max(radius + 0.4, 0.8), 2.2) + MAX_KMH * hours / KM_PER_DEG
    before, now = pattern(e_lat, e_lon, centre, half), pattern(lat, lon, centre, half)
    if before.sum() < 1 or now.sum() < 1:
        return None
    n = 2 * before.shape[0]
    c = np.fft.irfft2(np.fft.rfft2(now, (n, n)) * np.conj(np.fft.rfft2(before, (n, n))), (n, n))
    m = int(MAX_KMH * hours / KM_PER_DEG / GRID)
    c = np.roll(c, (m, m), (0, 1))[:2 * m + 1, :2 * m + 1]
    y, x = np.mgrid[-m:m + 1, -m:m + 1]
    c = np.where(np.hypot(y, x) <= m, c, 0)
    i, j = np.unravel_index(np.argmax(c), c.shape)
    if c.max() / math.sqrt((before ** 2).sum() * (now ** 2).sum()) <= MATCH:
        return None
    return (j - m) * GRID * KM_PER_DEG / hours, (i - m) * GRID * KM_PER_DEG / hours


def path(east, north, motion, reach_km, within_h):
    """Moving flashes at (east, north) km from home: hours until the first is within reach_km (None: never),
    and how close any of them comes within within_h hours."""
    d2 = east ** 2 + north ** 2
    v2 = float(motion @ motion)
    if v2 < 25:                                          # under 5 km/h: standing still
        return None, float(np.sqrt(d2.min()))
    toward = east * motion[0] + north * motion[1]
    disc = toward ** 2 - v2 * (d2 - reach_km ** 2)
    hits = (disc >= 0) & (toward < 0)
    eta = max(float(((-toward[hits] - np.sqrt(disc[hits])) / v2).min()), 0.0) if hits.any() else None
    s = np.clip(-toward / v2, 0, within_h)
    return eta, float(np.hypot(east + s * motion[0], north + s * motion[1]).min())


def steer(storms, members, e_lat, e_lon, hours, winds, cfg):
    """Add motion, arrival and closest approach to each storm. members: each storm's (lat, lon) flashes, same order."""
    kx = KM_PER_DEG * math.cos(math.radians(cfg.lat))
    for s, (lat, lon) in zip(storms, members):
        v = storm_motion(wind_at(winds, s["lat"], s["lon"]), lightning_motion(lat, lon, e_lat, e_lon, hours))
        cells = np.unique(np.round(np.c_[lat, lon] / 0.05), axis=0) * 0.05
        eta, near = path((cells[:, 1] - cfg.lon) * kx, (cells[:, 0] - cfg.lat) * KM_PER_DEG, v, cfg.overhead_km,
                         cfg.path_hours)
        x, y = (s["lon"] - cfg.lon) * kx, (s["lat"] - cfg.lat) * KM_PER_DEG
        closing = -float(v @ np.array([x, y])) / max(math.hypot(x, y), 1.0)
        if s["nearest_km"] <= cfg.overhead_km:
            eta = 0.0 if closing > 5 else None
        elif eta:                                        # its nearest side may close in while its centre passes by
            closing = (s["nearest_km"] - cfg.overhead_km) / eta
        elif eta is None:
            closing = min(closing, 5.0)                  # it misses home, so it isn't "approaching"
        s.update(speed_kmh=float(np.hypot(*v)), closing_kmh=closing, eta_hours=eta, path_km=near)
    etas = [s["eta_hours"] for s in storms if s["eta_hours"] is not None]
    return {"km": min((s["path_km"] for s in storms), default=None), "eta_hours": min(etas, default=None)}
