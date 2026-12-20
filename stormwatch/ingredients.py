"""Storm ingredients from forecast models (three, plus Météo-France for the day ahead), with the rule chosen by the replay test.

Per 3-hour window, a model signals a storm when it forecasts thunder itself, or shows storm energy
(CAPE) or instability (lifted index) together with enough rain. Each model provides different
variables, so the rule uses whatever it has. See results/replay.md for how the thresholds were picked."""
from datetime import datetime, timezone

import requests

from .replay import DAY1_MODELS, EXTRA_SHORT, MODELS, VARS, derive, rule_fires, windows_from_hourly

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def fetch_model(cfg, model, session):
    r = session.get(FORECAST_URL, timeout=30, params={
        "latitude": cfg.lat, "longitude": cfg.lon, "timezone": "UTC", "models": model,
        "hourly": ",".join(VARS + EXTRA_SHORT.get(model, [])), "forecast_hours": cfg.forecast_hours})
    r.raise_for_status()
    hourly = r.json()["hourly"]
    times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in hourly["time"]]
    names = VARS + EXTRA_SHORT.get(model, [])
    return derive({v: {t: x for t, x in zip(times, hourly.get(v) or []) if x is not None} for v in names})


def signals(model_windows, cfg, now):
    """For each window: which models signal a storm. Near windows use the short-range rule."""
    out = {}
    all_windows = sorted({w for mw in model_windows.values() for w in mw})
    for w in all_windows:
        hours_ahead = (w - now).total_seconds() / 3600
        short = hours_ahead < 12
        rule = cfg.ingredients_short if short else cfg.ingredients_day1
        out[w] = sorted(m for m, mw in model_windows.items()
                        if not (short and m in DAY1_MODELS) and rule_fires(mw.get(w), rule))
    return out


def fetch_ingredients(cfg, session=None, now=None):
    s = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    model_windows, failed = {}, []
    for m in MODELS + DAY1_MODELS:
        try:
            model_windows[m] = windows_from_hourly(fetch_model(cfg, m, s))
        except (requests.RequestException, KeyError, ValueError) as e:
            failed.append(f"{m}: {type(e).__name__}")
    if not model_windows:
        raise RuntimeError("no model data: " + "; ".join(failed))
    sig = signals(model_windows, cfg, now)
    return {"models": sorted(model_windows), "failed": failed, "raw": model_windows,
            "windows": [{"start": w, "models": ms} for w, ms in sig.items()
                        if (w - now).total_seconds() > -3 * 3600]}
