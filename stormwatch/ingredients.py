"""Storm ingredients from forecast models (three, plus Météo-France for the day ahead), with the rule chosen by the replay test.

Per 3-hour window, a model signals a storm when it forecasts thunder itself, or shows storm energy
(CAPE) or instability (lifted index) together with enough rain. Each model provides different
variables, so the rule uses whatever it has. See results/replay.md for how the thresholds were picked."""
import json
import zlib
from datetime import datetime, timedelta, timezone

import requests

from .replay import (DAY1_MODELS, EXTRA_SHORT, MODELS, PREV_URL, VARS, area_points, derive, merge_windows,
                     parse_points, rule_fires, windows_from_hourly)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
EXTRAS_EVERY = timedelta(minutes=60)     # how long the area check and the previous run are reused at most
EXTRAS_AT_LEAST = timedelta(minutes=10)  # and at least, even when model runs arrive one after another


def fetch_area(cfg, model, session):
    pts = area_points(cfg.lat, cfg.lon)
    r = session.get(FORECAST_URL, timeout=30, params={
        "latitude": ",".join(str(a) for a, _ in pts), "longitude": ",".join(str(b) for _, b in pts),
        "timezone": "UTC", "models": model, "hourly": ",".join(VARS), "forecast_hours": cfg.forecast_hours})
    r.raise_for_status()
    return merge_windows([windows_from_hourly(p) for p in parse_points(r.json(), VARS)])


def fetch_previous_run(cfg, model, session):
    """The same hours as forecast by the run about a day earlier: does each new run keep the storm?"""
    r = session.get(PREV_URL, timeout=30, params={
        "latitude": cfg.lat, "longitude": cfg.lon, "timezone": "UTC", "models": model, "forecast_days": 2,
        "hourly": ",".join(v + "_previous_day1" for v in VARS)})
    r.raise_for_status()
    return windows_from_hourly(parse_points(r.json(), VARS, "_previous_day1")[0])


def to_json(windows):
    return {m: {t.isoformat(): w for t, w in ws.items()} for m, ws in windows.items()}


def from_json(windows):
    return {m: {datetime.fromisoformat(t): w for t, w in ws.items()} for m, ws in (windows or {}).items()}


def run_marks(model_windows, now):
    """A short mark per model and upcoming window (3 to 36 h ahead), which changes when a new model run comes in."""
    return {m: {t.isoformat(): zlib.crc32(json.dumps(w, sort_keys=True).encode()) for t, w in ws.items()
                if timedelta(0) < t - now < timedelta(hours=36)} for m, ws in model_windows.items()}


def new_run(old, new):
    return any(t in old.get(m, {}) and old[m][t] != mark for m, ws in new.items() for t, mark in ws.items())


def fetch_extras(cfg, session, now, previous=None, model_windows=None):
    """Area and previous-run windows. Reused from the last outlook for up to an hour to stay well inside
    Open-Meteo's free daily limit, but fetched again as soon as a new model run shows up at home: on 2026-12-22 the
    storm chance said 50% for half an hour, not 80%, because it mixed new home forecasts with old ones around it."""
    old = (previous or {}).get("extras")
    marks = run_marks(model_windows or {}, now)
    if old:
        age = now - datetime.fromisoformat(old["at"])
        if age < EXTRAS_AT_LEAST or (age < EXTRAS_EVERY and not new_run(old.get("runs") or {}, marks)):
            return old
    area, prev = {}, {}
    for m in MODELS + DAY1_MODELS:
        try:
            area[m] = fetch_area(cfg, m, session)
        except (requests.RequestException, KeyError, ValueError, TypeError):
            pass
    for m in MODELS:
        try:
            prev[m] = fetch_previous_run(cfg, m, session)
        except (requests.RequestException, KeyError, ValueError, TypeError):
            pass
    if not area and not prev:
        return old
    return {"at": now.isoformat(), "runs": marks, "area": to_json(area), "prev": to_json(prev)}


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


def fetch_ingredients(cfg, session=None, now=None, previous=None):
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
            "extras": fetch_extras(cfg, s, now, previous, model_windows),
            "windows": [{"start": w, "models": ms} for w, ms in sig.items()
                        if (w - now).total_seconds() > -3 * 3600]}
