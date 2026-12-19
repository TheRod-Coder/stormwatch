"""Extra opinion: tutiempo.net's hourly forecast (next 24 h) and daily forecast (7 days).

Free with a key: register at https://api.tutiempo.net/en/ and set TUTIEMPO_KEY.
Terms: cite https://en.tutiempo.net as the source. It gives text and icons only, no storm
ingredients and no archive, so it can't be replayed. It runs as a shadow source: logged next to our
warnings in status.json (and data-branch history), never changing the alert level."""
import os

import requests

URL = "https://api.tutiempo.net/json/"
STORM_WORDS = ("storm", "thunder")


def is_storm(text):
    t = (text or "").lower()
    return any(w in t for w in STORM_WORDS)


def parse(data):
    hours, days = [], []
    hourly = next((v for k, v in data.items() if "hour_hour" in k and isinstance(v, dict)), {})
    for entry in hourly.values():
        if isinstance(entry, dict):
            hours.append({"date": entry.get("date"), "hour": entry.get("hour_data"),
                          "text": entry.get("text"), "storm": is_storm(entry.get("text"))})
    for key, entry in data.items():
        if key.startswith("day") and isinstance(entry, dict):
            days.append({"date": entry.get("date"), "text": entry.get("text"), "storm": is_storm(entry.get("text"))})
    return {"hours": hours, "days": days,
            "storm_hours": [h for h in hours if h["storm"]], "storm_days": [d for d in days if d["storm"]]}


def fetch_tutiempo(cfg, session=None):
    key = os.environ.get("TUTIEMPO_KEY")
    if not key:
        return None
    s = session or requests
    r = s.get(URL, timeout=20, params={"lan": "en", "apid": key, "ll": f"{cfg.lat},{cfg.lon}"})
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(f"tutiempo: {data['error']}")
    return parse(data)
