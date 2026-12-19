"""Replay past storms: how well would each forecast signal have warned Montevideo?

Truth: thunder reports (TS, VCTS) at Carrasco airport (SUMU), from Iowa State's METAR archive.
Forecasts: Open-Meteo's archives of three models, at two lead times:
  - "short": the latest run before each hour (lead of roughly 0 to 12 hours)
  - "day1":  the run from the day before (lead of 24 to 48 hours), which is at least 6 hours of warning.

Run: python -m stormwatch.replay --start 2023-01-01 --out results/
"""
import argparse
import csv
import io
import itertools
import json
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
HIST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
PREV_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
AIRPORT = {"station": "SUMU", "lat": -34.84, "lon": -56.03}
MODELS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"]
VARS = ["cape", "lifted_index", "precipitation", "weather_code"]
WINDOW_H = 3


def window_of(t):
    return t.replace(hour=t.hour - t.hour % WINDOW_H, minute=0, second=0, microsecond=0)


# ---------- truth ----------

def parse_metar_csv(text):
    """Return the set of 3-hour UTC windows with thunder reported at or near the airport."""
    storms, reported = set(), set()
    for row in csv.DictReader(io.StringIO(text)):
        try:
            t = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            continue
        reported.add(window_of(t))
        if "TS" in (row.get("wxcodes") or ""):
            storms.add(window_of(t))
    return storms, reported


def fetch_truth(start, end, session):
    r = session.get(IEM_URL, timeout=300, params={
        "station": AIRPORT["station"], "data": "wxcodes", "tz": "Etc/UTC", "format": "onlycomma",
        "latlon": "no", "missing": "M", "report_type": [3, 4],
        "year1": start.year, "month1": start.month, "day1": start.day,
        "year2": end.year, "month2": end.month, "day2": end.day})
    r.raise_for_status()
    return parse_metar_csv(r.text)


# ---------- forecasts ----------

def fetch_model(model, lead, start, end, session):
    """Hourly forecast values for one model and lead, as {variable: {hour: value}}."""
    out = defaultdict(dict)
    chunk = start
    while chunk <= end:
        chunk_end = min(date(chunk.year, 12, 31), end)
        suffix = "" if lead == "short" else "_previous_day1"
        url = HIST_URL if lead == "short" else PREV_URL
        params = {"latitude": AIRPORT["lat"], "longitude": AIRPORT["lon"], "timezone": "UTC",
                  "models": model, "start_date": chunk.isoformat(), "end_date": chunk_end.isoformat(),
                  "hourly": ",".join(v + suffix for v in VARS)}
        for attempt in range(4):
            r = session.get(url, params=params, timeout=300)
            if r.status_code != 429:
                break
            time.sleep(60)
        r.raise_for_status()
        hourly = r.json()["hourly"]
        times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in hourly["time"]]
        for v in VARS:
            for t, x in zip(times, hourly.get(v + suffix) or []):
                if x is not None:
                    out[v][t] = x
        chunk = chunk_end + timedelta(days=1)
    return out


def windows_from_hourly(series):
    """Summarise hourly values into 3-hour windows: max CAPE, min lifted index, total rain, max weather code."""
    agg = defaultdict(lambda: {"cape": None, "lifted_index": None, "precipitation": 0.0, "weather_code": None})
    for v, values in series.items():
        for t, x in values.items():
            w = agg[window_of(t)]
            if v == "precipitation":
                w[v] += x
            elif v == "lifted_index":
                w[v] = x if w[v] is None else min(w[v], x)
            else:
                w[v] = x if w[v] is None else max(w[v], x)
    return dict(agg)


# ---------- signals ----------

def rule_fires(w, rule):
    if w is None:
        return False
    kind = rule["kind"]
    rain = w["precipitation"] >= rule.get("rain", 0)
    if kind == "thunder_code":
        return w["weather_code"] is not None and w["weather_code"] >= 95
    if kind == "cape_rain":
        return w["cape"] is not None and w["cape"] >= rule["cape"] and rain
    if kind == "li_rain":
        return w["lifted_index"] is not None and w["lifted_index"] <= rule["li"] and rain
    if kind == "combo":
        # Whatever the model provides: its own thunder forecast, or storm energy, or instability, with rain.
        code = w["weather_code"] is not None and w["weather_code"] >= 95
        cape = w["cape"] is not None and w["cape"] >= rule["cape"] and rain
        li = w["lifted_index"] is not None and w["lifted_index"] <= rule["li"] and rain
        return code or cape or li
    raise ValueError(kind)


def candidate_rules():
    yield {"kind": "thunder_code"}
    for cape, rain in itertools.product([250, 500, 750, 1000, 1500, 2000], [0.1, 0.5, 1, 2, 5]):
        yield {"kind": "cape_rain", "cape": cape, "rain": rain}
    for li, rain in itertools.product([0, -1, -2, -3, -4, -6], [0.1, 0.5, 1, 2, 5]):
        yield {"kind": "li_rain", "li": li, "rain": rain}
    for cape, li, rain in itertools.product([250, 500, 1000], [0, -2], [0.5, 1, 2, 5]):
        yield {"kind": "combo", "cape": cape, "li": li, "rain": rain}


def score(predicted, storms, windows, slack=1):
    """Hits count when a storm is within `slack` windows (3 h) of a warned window, and vice versa."""
    near = lambda w, s: any(w + timedelta(hours=WINDOW_H * k) in s for k in range(-slack, slack + 1))
    hits = sum(1 for s in storms if s in windows and near(s, predicted))
    misses = sum(1 for s in storms if s in windows) - hits
    false = sum(1 for p in predicted if p in windows and not near(p, storms))
    pod = hits / (hits + misses) if hits + misses else 0.0
    far = false / (len(predicted & windows)) if predicted & windows else 0.0
    csi = hits / (hits + misses + false) if hits + misses + false else 0.0
    return {"hits": hits, "misses": misses, "false_alarms": false, "pod": pod, "far": far, "csi": csi}


def evaluate(model_windows, storms, windows, min_models):
    """Score every rule when at least `min_models` models must agree."""
    results = []
    for rule in candidate_rules():
        counts = defaultdict(int)
        for mw in model_windows.values():
            for w, vals in mw.items():
                if rule_fires(vals, rule):
                    counts[w] += 1
        predicted = {w for w, c in counts.items() if c >= min_models}
        results.append(dict(rule=rule, min_models=min_models, **score(predicted, storms, windows)))
    return results


def describe(rule):
    if rule["kind"] == "thunder_code":
        return "model forecasts a thunderstorm"
    if rule["kind"] == "cape_rain":
        return f"CAPE >= {rule['cape']} J/kg and rain >= {rule['rain']} mm in 3 h"
    if rule["kind"] == "combo":
        return (f"thunder forecast, or CAPE >= {rule['cape']} or lifted index <= {rule['li']}, "
                f"with rain >= {rule['rain']} mm in 3 h")
    return f"lifted index <= {rule['li']} and rain >= {rule['rain']} mm in 3 h"


def report(all_results, storms, windows, start, end):
    lines = [f"# Storm replay: Carrasco airport, {start} to {end}", "",
             f"{len(storms & windows)} three-hour windows with thunder, out of {len(windows)} with reports.",
             "Hit rate = share of thunder windows warned (within 3 h). False alarms = share of warnings with no thunder.",
             ""]
    for lead, results in all_results.items():
        title = "Day-before forecasts (24 to 48 h ahead)" if lead == "day1" else "Latest forecasts (0 to about 12 h ahead)"
        lines += [f"## {title}", "", "| Signal | Models agreeing | Hit rate | False alarms | Score (CSI) |",
                  "| --- | --- | --- | --- | --- |"]
        best = sorted(results, key=lambda r: -r["csi"])[:10]
        for k in (1, 2, 3):
            code = next(r for r in results if r["rule"]["kind"] == "thunder_code" and r["min_models"] == k)
            if code not in best:
                best.append(code)
        for r in best:
            lines.append(f"| {describe(r['rule'])} | {r['min_models']} of 3 | {r['pod']:.0%} | {r['far']:.0%} | {r['csi']:.2f} |")
        lines.append("")
    return "\n".join(lines)


def model_report(per_model):
    lines = ["## Each model alone (best signal for that model)", "",
             "| Lead | Model | Windows with data | Best signal | Hit rate | False alarms | CSI |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for lead, models in per_model.items():
        for m, d in models.items():
            best = max(d["results"], key=lambda r: r["csi"])
            cov = ", ".join(f"{k} {v}" for k, v in d["coverage"].items())
            lines.append(f"| {lead} | {m} | {d['windows']} ({cov}) | {describe(best['rule'])} | "
                         f"{best['pod']:.0%} | {best['far']:.0%} | {best['csi']:.2f} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=(date.today() - timedelta(days=2)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    args = ap.parse_args(argv)
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    s = requests.Session()
    s.headers["User-Agent"] = "stormwatch-replay"

    storms, windows = fetch_truth(start, end, s)
    all_results, per_model = {}, {"short": {}, "day1": {}}
    for lead in ("short", "day1"):
        model_windows = {}
        for m in MODELS:
            try:
                model_windows[m] = windows_from_hourly(fetch_model(m, lead, start, end, s))
                print(f"{lead} {m}: {len(model_windows[m])} windows")
            except requests.RequestException as e:
                print(f"{lead} {m}: failed ({e})")
        all_results[lead] = [r for k in (1, 2, 3) if k <= len(model_windows)
                             for r in evaluate(model_windows, storms, windows, k)]
        for m, mw in model_windows.items():
            coverage = {v: sum(1 for w in mw.values() if w[v] is not None) for v in ("cape", "lifted_index", "weather_code")}
            per_model[lead][m] = {"windows": len(mw), "coverage": coverage,
                                  "results": evaluate({m: mw}, storms, windows, 1)}

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "replay.md").write_text(report(all_results, storms, windows, start, end)
                                        + model_report(per_model))
    (args.out / "replay.json").write_text(json.dumps(all_results, indent=1))
    print((args.out / "replay.md").read_text())


if __name__ == "__main__":
    main()
