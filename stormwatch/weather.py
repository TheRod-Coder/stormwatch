"""Everyday weather for home: now, the next 48 hours (rain, wind), and calm spells to walk the dog.

Data: Open-Meteo's best-match forecast (one call). Pressure history comes from the Carrasco METAR
reports in upstream.py."""
from datetime import datetime, timedelta, timezone

import requests

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
NOW_VARS = ["temperature_2m", "apparent_temperature", "relative_humidity_2m", "weather_code", "precipitation",
            "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m", "pressure_msl"]
HOUR_VARS = ["temperature_2m", "precipitation", "precipitation_probability", "weather_code",
             "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m"]
SHORT = {"temperature_2m": "temp", "apparent_temperature": "feels_like", "relative_humidity_2m": "humidity",
         "weather_code": "code", "precipitation": "rain_mm", "precipitation_probability": "rain_prob",
         "wind_speed_10m": "wind_kmh", "wind_gusts_10m": "gust_kmh", "wind_direction_10m": "wind_dir",
         "pressure_msl": "pressure_hpa"}


def utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def parse(js):
    cur = js.get("current") or {}
    now = {SHORT[k]: cur.get(k) for k in NOW_VARS}
    now["time"] = utc(cur["time"]) if cur.get("time") else None
    h = js["hourly"]
    hours = [{"t": utc(t), **{SHORT[k]: (h.get(k) or [None] * len(h["time"]))[i] for k in HOUR_VARS}}
             for i, t in enumerate(h["time"])]
    return {"now": now, "hours": hours}


def fetch_weather(cfg, session=None):
    s = session or requests.Session()
    for attempt in range(2):                     # Open-Meteo sometimes stalls; one quick retry
        try:
            r = s.get(FORECAST_URL, timeout=20, params={
                "latitude": cfg.lat, "longitude": cfg.lon, "timezone": "UTC", "wind_speed_unit": "kmh",
                "current": ",".join(NOW_VARS), "hourly": ",".join(HOUR_VARS), "forecast_hours": cfg.forecast_hours})
            break
        except requests.Timeout:
            if attempt == 1:
                raise
    r.raise_for_status()
    return parse(r.json())


OBS_FRESH = timedelta(minutes=100)


def use_observed(now_wx, station, now):
    """The forecast's 'now' is a model guess; the airport's latest report is what is really happening.
    Replace sky and temperature with Carrasco's report when it is fresh. Feels-like moves with the temperature."""
    if not now_wx or not station or station.get("sky_code") is None or not station.get("last_report"):
        return now_wx
    t = datetime.fromisoformat(station["last_report"])
    if now - t > OBS_FRESH:
        return now_wx
    out = dict(now_wx, code=station["sky_code"], observed_at=station["last_report"], model_code=now_wx.get("code"))
    if station.get("temp_c") is not None:
        if out.get("temp") is not None and out.get("feels_like") is not None:
            out["feels_like"] = round(out["feels_like"] + station["temp_c"] - out["temp"], 1)
        out["temp"] = station["temp_c"]
    if station["sky_code"] < 50:
        out["rain_mm"] = 0.0
    return out


def storm_hours(forecast, ingredients, lightning, threshold, now, tz="America/Montevideo", predictor=None):
    """Hours that some storm layer flags: ensemble windows over the alert line, model ingredient windows,
    the arrival of a storm that is on its way, and the next 12 hours while our own predictor warns. Ensemble times come in local time without a zone;
    they get one here, or comparing them with UTC hours crashes (it did on Dec 22, 2026)."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(tz)
    aware = lambda t: t if t.tzinfo else t.replace(tzinfo=zone)
    spans = []
    for w in (forecast or {}).get("windows", []):
        if w["probability"] >= threshold:
            spans.append((aware(w["start"]), aware(w["end"]) + timedelta(hours=1)))
    for w in (ingredients or {}).get("windows", []):
        if w["models"]:
            spans.append((w["start"], w["start"] + timedelta(hours=3)))
    for st in (lightning or {}).get("storms", []):
        if st.get("eta_hours") is not None:
            t = now + timedelta(hours=st["eta_hours"])
            spans.append((t - timedelta(hours=1), t + timedelta(hours=2)))
    p12 = (predictor or {}).get("next12")
    if p12 and p12.get("chance") is not None and p12["chance"] >= p12["alert_at"]:
        spans.append((now, now + timedelta(hours=12)))
    return spans


def calm_hour(h, spans, cfg):
    end = h["t"] + timedelta(hours=1)
    if any(a < end and h["t"] < b for a, b in spans):   # the hour overlaps a flagged span
        return False
    rain = h["rain_mm"] or 0
    prob = h["rain_prob"] if h["rain_prob"] is not None else 0
    gust = h["gust_kmh"] or 0
    code = h["code"] or 0
    return rain < cfg.calm_rain_mm and prob < cfg.calm_rain_prob and gust < cfg.calm_gust_kmh and code < 95


def calm_spells(hours, spans, cfg, now):
    """Calm now and until when; otherwise the next calm spell of at least calm_min_hours."""
    upcoming = [h for h in hours if h["t"] + timedelta(hours=1) > now]
    flags = [(h["t"], calm_hour(h, spans, cfg)) for h in upcoming]
    runs, start = [], None
    for i, (t, ok) in enumerate(flags):
        if ok and start is None:
            start = t
        if start is not None and (not ok or i == len(flags) - 1):
            end = t if not ok else t + timedelta(hours=1)
            runs.append((start, end, i == len(flags) - 1 and ok))
            start = None
    if not runs:
        return {"now": False, "until": None, "next_start": None, "next_end": None, "open_ended": False}
    first = runs[0]
    if flags and flags[0][1]:
        return {"now": True, "until": first[1], "next_start": None, "next_end": None, "open_ended": first[2]}
    long_enough = [r for r in runs if (r[1] - r[0]).total_seconds() >= cfg.calm_min_hours * 3600]
    if not long_enough:
        return {"now": False, "until": None, "next_start": None, "next_end": None, "open_ended": False}
    nxt = long_enough[0]
    return {"now": False, "until": None, "next_start": nxt[0], "next_end": nxt[1], "open_ended": nxt[2]}


def rain_3h(hours, now, within_h):
    """Wettest 3 consecutive hours in the next `within_h` hours: (mm, start)."""
    ahead = [h for h in hours if now - timedelta(hours=1) < h["t"] <= now + timedelta(hours=within_h)]
    best = (0.0, None)
    for i in range(len(ahead)):
        total = sum((h["rain_mm"] or 0) for h in ahead[i:i + 3])
        if total > best[0]:
            best = (round(total, 1), ahead[i]["t"])
    return best


def max_gust(hours, now, within_h):
    ahead = [h for h in hours if now - timedelta(hours=1) < h["t"] <= now + timedelta(hours=within_h)
             and h["gust_kmh"] is not None]
    if not ahead:
        return None, None
    top = max(ahead, key=lambda h: h["gust_kmh"])
    return round(top["gust_kmh"]), top["t"]
