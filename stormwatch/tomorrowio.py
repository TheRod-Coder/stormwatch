"""Tomorrow.io thunderstorm probability, free plan (500 calls a day, 25 an hour).

Needs a free API key in the TOMORROW_API_KEY secret; without one this source is simply skipped.
We ask every 30 minutes (48 calls a day) and reuse the last answer in between.

Watched only for now: it shows on the page and goes in the log, but does not change the alert level.
The free plan has no past forecasts to test it on, so it earns a say only after a few weeks of its
own live record are scored against Carrasco thunder (score_log below)."""
import os
from datetime import datetime, timedelta, timezone

import requests

URL = "https://api.tomorrow.io/v4/timelines"
FIELDS = "thunderstormProbability,precipitationProbability,weatherCode"
REFRESH = timedelta(minutes=30)
HOURS = 48
THUNDER_CODES = {8000}          # Tomorrow.io weatherCode for thunderstorm


def parse(payload):
    """Hourly rows from either the timelines or the forecast endpoint's answer."""
    data = payload.get("data") or {}
    if data.get("timelines"):
        intervals = data["timelines"][0].get("intervals", [])
        rows = [(i["startTime"], i.get("values", {})) for i in intervals]
    else:
        rows = [(h["time"], h.get("values", {})) for h in (payload.get("timelines") or {}).get("hourly", [])]
    out = []
    for t, v in rows:
        p = v.get("thunderstormProbability")
        out.append({"t": datetime.fromisoformat(t.replace("Z", "+00:00")).isoformat(),
                    "thunder": None if p is None else round(p / 100, 3),
                    "rain": None if v.get("precipitationProbability") is None else round(v["precipitationProbability"] / 100, 3),
                    "storm_code": v.get("weatherCode") in THUNDER_CODES})
    return out


def fetch_tomorrow(cfg, now=None, session=None, previous=None, key=None):
    key = key if key is not None else os.environ.get("TOMORROW_API_KEY", "")
    if not key:
        return None
    now = now or datetime.now(timezone.utc)
    keep = lambda hours: [h for h in hours if datetime.fromisoformat(h["t"]) + timedelta(hours=1) > now]
    if previous and previous.get("fetched") and now - datetime.fromisoformat(previous["fetched"]) < REFRESH:
        return {**previous, "hours": keep(previous.get("hours", []))}
    s = session or requests.Session()
    params = {"location": f"{round(cfg.lat, 1)},{round(cfg.lon, 1)}", "fields": FIELDS, "timesteps": "1h",
              "startTime": "now", "endTime": f"nowPlus{HOURS}h", "units": "metric", "apikey": key}
    try:
        r = s.get(URL, params=params, timeout=30)
    except requests.RequestException:
        raise RuntimeError("Tomorrow.io did not answer") from None        # never echo the URL, it holds the key
    if r.status_code == 429:
        raise RuntimeError("Tomorrow.io free limit reached")
    if not r.ok:
        raise RuntimeError(f"Tomorrow.io answered {r.status_code}")
    return {"fetched": now.isoformat(), "hours": keep(parse(r.json()))}


def max_within(block, now, hours=12):
    vals = [h["thunder"] for h in (block or {}).get("hours", [])
            if h.get("thunder") is not None and datetime.fromisoformat(h["t"]) < now + timedelta(hours=hours)]
    return max(vals, default=None)


def score_log(rows, thunder, field="tomorrow_max_12h", hours=12):
    """Brier skill of a logged 'highest chance in the next 12 h' against thunder reports (UTC times)."""
    pairs = []
    for r in rows:
        p = r.get(field)
        if p is None:
            continue
        t0 = datetime.fromisoformat(r["t"])
        pairs.append((p, any(t0 < t <= t0 + timedelta(hours=hours) for t in thunder)))
    if not pairs:
        return None
    base = sum(y for _, y in pairs) / len(pairs)
    bs = sum((p - y) ** 2 for p, y in pairs) / len(pairs)
    bc = sum((base - y) ** 2 for _, y in pairs) / len(pairs) or 1
    return {"steps": len(pairs), "thunder_share": round(base, 3), "brier_skill": round(1 - bs / bc, 2)}
