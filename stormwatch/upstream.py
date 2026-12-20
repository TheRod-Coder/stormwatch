"""Upstream weather stations: airports in Argentina, Uruguay and southern Brazil (METAR reports).

Storm lines usually reach Montevideo from the west, northwest or southwest. When the airports they cross
report thunder, a sharp pressure drop or strong gusts, that is a heads-up of a few hours.
Data: Iowa State University's METAR archive (IEM), updated about every 30 to 60 minutes."""
import csv
import io
import time
from datetime import datetime, timedelta, timezone

import requests

from .geo import bearing_deg, compass, distance_km

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
INHG_TO_HPA = 33.8639

STATIONS = {
    "SUMU": "Carrasco (Montevideo)", "SULS": "Laguna del Sauce", "SUCA": "Colonia", "SUDU": "Durazno",
    "SUPU": "Paysandú", "SUSO": "Salto", "SAEZ": "Ezeiza", "SABE": "Aeroparque", "SADF": "San Fernando",
    "SAAG": "Gualeguaychú", "SAAC": "Concordia", "SAAP": "Paraná", "SAAV": "Santa Fe", "SAAR": "Rosario",
    "SAZM": "Mar del Plata", "SBPK": "Pelotas", "SBUG": "Uruguaiana",
}


def parse_rows(text):
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        try:
            t = datetime.strptime(r["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            lat, lon = float(r["lat"]), float(r["lon"])
        except (KeyError, ValueError):
            continue
        num = lambda k: float(r[k]) if r.get(k) not in (None, "", "M", "T") else None
        alti = num("alti")
        rows.append({"station": r["station"], "t": t, "lat": lat, "lon": lon,
                     "wx": "" if r.get("wxcodes") in (None, "M") else r["wxcodes"],
                     "hpa": alti * INHG_TO_HPA if alti else None, "gust_kt": num("gust"),
                     "wind_kt": num("sknt"), "wind_dir": num("drct"),
                     "sky": [r[k] for k in ("skyc1", "skyc2", "skyc3") if r.get(k) not in (None, "", "M")],
                     "temp_c": round((num("tmpf") - 32) / 1.8, 1) if num("tmpf") is not None else None})
    return rows


def fetch_rows(start, end, session, stations=STATIONS, retries=0):
    """retries: how many times to wait and retry when IEM says too many requests (replay only)."""
    params = {
        "station": list(stations), "data": ["wxcodes", "alti", "gust", "sknt", "drct", "skyc1", "skyc2", "skyc3", "tmpf"], "tz": "Etc/UTC",
        "format": "onlycomma", "latlon": "yes", "missing": "M", "report_type": [3, 4],
        "year1": start.year, "month1": start.month, "day1": start.day, "hour1": start.hour, "minute1": start.minute,
        "year2": end.year, "month2": end.month, "day2": end.day, "hour2": end.hour, "minute2": end.minute}
    for attempt in range(retries + 1):
        r = session.get(IEM_URL, timeout=300, params=params)
        if r.status_code != 429 or attempt == retries:
            break
        time.sleep(30 * (attempt + 1))
    r.raise_for_status()
    return parse_rows(r.text)


COVER = {"FEW": 1, "SCT": 2, "BKN": 2, "OVC": 3, "VV": 3}


def sky_code(wx, sky):
    """What the airport sees now, as a WMO weather code like the forecast uses (0 clear ... 95 thunder)."""
    w = wx or ""
    if "TS" in w:
        return 95
    strength = 0 if w.startswith("-") else 2 if w.startswith("+") else 1
    if "SH" in w and ("RA" in w or "GR" in w or "GS" in w):
        return (80, 81, 82)[strength]
    if "RA" in w:
        return (61, 63, 65)[strength]
    if "DZ" in w:
        return (51, 53, 55)[strength]
    if "FG" in w and "BCFG" not in w and "MIFG" not in w:
        return 45
    return max([COVER.get(c, 0) for c in sky] + [0])


def pressure_change(obs, hours, now):
    """hPa change over the last `hours`, from the newest report back to the closest older one."""
    with_p = [o for o in obs if o["hpa"] is not None]
    if not with_p:
        return None
    newest = with_p[-1]
    target = newest["t"] - timedelta(hours=hours)
    older = [o for o in with_p if abs((o["t"] - target).total_seconds()) <= 1200]
    return round(newest["hpa"] - older[0]["hpa"], 1) if older else None


def summarise(rows, cfg, now):
    by_station = {}
    for r in sorted(rows, key=lambda r: r["t"]):
        by_station.setdefault(r["station"], []).append(r)
    out = []
    for st, obs in by_station.items():
        last = obs[-1]
        recent = [o for o in obs if now - o["t"] <= timedelta(hours=cfg.upstream_thunder_hours)]
        thunder = [o for o in recent if "TS" in o["wx"]]
        gusts = [o["gust_kt"] for o in recent if o["gust_kt"]]
        out.append({
            "station": st, "name": STATIONS.get(st, st),
            "distance_km": round(distance_km(cfg.lat, cfg.lon, last["lat"], last["lon"])),
            "direction": compass(bearing_deg(cfg.lat, cfg.lon, last["lat"], last["lon"])),
            "lat": round(last["lat"], 2), "lon": round(last["lon"], 2),
            "last_report": last["t"].isoformat(), "weather": last["wx"],
            "thunder_minutes_ago": round((now - thunder[-1]["t"]).total_seconds() / 60) if thunder else None,
            "pressure_1h": pressure_change(obs, 1, now), "pressure_3h": pressure_change(obs, 3, now),
            "max_gust_kt": max(gusts) if gusts else None,
            "wind_kt": last.get("wind_kt"), "wind_dir": last.get("wind_dir"),
        })
        if st == "SUMU":   # pressure history for home, one point per report
            out[-1]["temp_c"] = last.get("temp_c")
            out[-1]["sky_code"] = sky_code(last["wx"], last.get("sky") or [])
            out[-1]["pressure_history"] = [[o["t"].isoformat(timespec="minutes"), round(o["hpa"], 1)]
                                           for o in obs if o["hpa"] is not None
                                           and now - o["t"] <= timedelta(hours=cfg.pressure_history_hours)]
    return sorted(out, key=lambda s: s["distance_km"])


def fetch_upstream(cfg, session=None, now=None):
    s = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    rows = fetch_rows(now - timedelta(hours=max(4, cfg.pressure_history_hours)), now + timedelta(minutes=5), s)
    return {"as_of": now, "stations": summarise(rows, cfg, now)}
