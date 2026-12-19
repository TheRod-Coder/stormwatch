"""Layer 2: storm probability from ensemble forecasts (Open-Meteo)."""
from datetime import datetime

import requests

ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"


def fetch_members(cfg, model, session=None):
    """Return (times, members), where members is a list of (cape[], precip[]) per run."""
    s = session or requests
    r = s.get(ENSEMBLE_URL, timeout=30, params={
        "latitude": cfg.lat, "longitude": cfg.lon, "timezone": cfg.timezone,
        "hourly": "cape,precipitation", "models": model,
        "forecast_hours": cfg.forecast_hours,
    })
    r.raise_for_status()
    return members_from_hourly(r.json()["hourly"])


def members_from_hourly(hourly):
    times = [datetime.fromisoformat(t) for t in hourly["time"]]
    members = []
    for key in sorted(hourly):
        if key == "cape" or key.startswith("cape_member"):
            suffix = key[len("cape"):]
            precip = hourly.get("precipitation" + suffix)
            if precip is not None:
                members.append((hourly[key], precip))
    return times, members


def storm_in_window(cape, precip, cfg):
    """Does this run show a storm in this window? Strong storm energy plus enough rain.

    Rain is summed over the window because ECMWF's ensemble is 3-hourly and its
    rain arrives spread across the hours."""
    cape = [c for c in cape if c is not None]
    rain = sum(p for p in precip if p is not None)
    return bool(cape) and max(cape) >= cfg.storm_cape and rain >= cfg.storm_precip


def window_probabilities(times, all_members, cfg):
    """Share of runs with a storm in each window. all_members mixes every model's runs."""
    out = []
    if not all_members:
        return out
    for start in range(0, len(times), cfg.window_hours):
        end = min(start + cfg.window_hours, len(times))
        hits = sum(1 for c, p in all_members if storm_in_window(c[start:end], p[start:end], cfg))
        out.append({"start": times[start], "end": times[end - 1], "probability": hits / len(all_members)})
    return out


def fetch_forecast(cfg, session=None):
    runs, times, used, failed = [], None, [], []
    for model in cfg.ensemble_models:
        try:
            t, m = fetch_members(cfg, model, session)
        except (requests.RequestException, KeyError, ValueError) as e:
            failed.append(f"{model}: {type(e).__name__}")
            continue
        if not m:
            failed.append(f"{model}: no runs returned")
            continue
        if times is None:
            times = t
        n = min(len(times), len(t))
        times = times[:n]
        runs = [(c[:n], p[:n]) for c, p in runs] + [(c[:n], p[:n]) for c, p in m]
        used.append(f"{model} ({len(m)} runs)")
    if not runs:
        raise RuntimeError("no ensemble data: " + "; ".join(failed))
    return {"models": used, "failed": failed, "runs": len(runs),
            "windows": window_probabilities(times, runs, cfg)}
