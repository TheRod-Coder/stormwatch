"""Google Maps Platform Weather API, as a comparison source only (it never raises the alert level).

Logs Google's hourly thunderstorm chance next to our own signals, so after a few weeks we can see
whether it catches storms ours miss or warns earlier. Needs the GOOGLE_WEATHER_KEY secret.
To stay inside the free monthly allowance it is called about every 15 minutes; runs in between reuse
the last answer, kept in state.json."""
import os
from datetime import datetime, timedelta, timezone

import requests

URL = "https://weather.googleapis.com/v1/forecast/hours:lookup"


def parse(js):
    hours = []
    for h in js.get("forecastHours", []):
        try:
            t = datetime.fromisoformat(h["interval"]["startTime"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        precip = h.get("precipitation") or {}
        hours.append({
            "t": t.isoformat(),
            "thunder_pct": h.get("thunderstormProbability"),
            "rain_pct": (precip.get("probability") or {}).get("percent"),
            "rain_mm": (precip.get("qpf") or {}).get("quantity"),
            "gust_kmh": ((h.get("wind") or {}).get("gust") or {}).get("value"),
            "condition": (h.get("weatherCondition") or {}).get("type"),
        })
    return hours


def fetch_google(cfg, now=None, cached=None, session=None, key=None):
    """Google's next 48 hours, or the cached copy when it is fresh enough. None when no key is set."""
    key = key or os.environ.get("GOOGLE_WEATHER_KEY")
    if not key:
        return None
    now = now or datetime.now(timezone.utc)
    if cached and now - datetime.fromisoformat(cached["fetched_at"]) < timedelta(minutes=cfg.google_every_minutes - 2):
        return cached
    r = (session or requests).get(URL, timeout=30, params={
        "key": key, "location.latitude": cfg.lat, "location.longitude": cfg.lon,
        "hours": 48, "pageSize": 48, "unitsSystem": "METRIC"})
    r.raise_for_status()
    return {"fetched_at": now.isoformat(), "hours": parse(r.json())}


def summary(google, now, within_h=12):
    """Highest thunderstorm chance in the next `within_h` hours: (percent, time) or (None, None)."""
    ahead = [h for h in (google or {}).get("hours", []) if h["thunder_pct"] is not None
             and now - timedelta(hours=1) < datetime.fromisoformat(h["t"]) <= now + timedelta(hours=within_h)]
    if not ahead:
        return None, None
    top = max(ahead, key=lambda h: h["thunder_pct"])
    return top["thunder_pct"], datetime.fromisoformat(top["t"])
