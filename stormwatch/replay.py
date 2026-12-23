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
MODELS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"]          # used by the live check
# Used by the live check only for windows 12 h or more ahead. In the replay (2023-2026), adding Météo-France
# ARPEGE raised day-before storm hits from 42% to 54% (false alarms 44% to 46%). Its archive had no short-range data.
DAY1_MODELS = ["meteofrance_arpege_world"]
# Free models we might add. The replay scores each alone and as a fourth voice next to MODELS.
CANDIDATES = ["ecmwf_aifs025_single", "ukmo_global_deterministic_10km", "meteofrance_arpege_world", "gem_global"]
VARS = ["cape", "lifted_index", "precipitation", "weather_code"]
# Extra storm ingredients for the predictor (the fixed rules ignore them). Directions are turned into
# two derived numbers per hour by derive(): wind shear (10 m to 500 hPa) and the flow from the north at 850 hPa.
# Open-Meteo's archives keep these only for GFS and ICON's latest runs (checked with probe_vars.py, Dec 2026),
# so the predictor uses them for the next 12 hours from those two models only.
_WINDS = ["wind_speed_500hPa", "wind_direction_500hPa", "wind_speed_850hPa", "wind_direction_850hPa",
          "wind_speed_10m", "wind_direction_10m", "dew_point_850hPa", "relative_humidity_700hPa"]
EXTRA_SHORT = {"gfs_seamless": _WINDS + ["convective_inhibition"], "icon_seamless": _WINDS}


def derive(series):
    """Replace raw wind speeds and directions with shear and northerly flow (km/h), hour by hour."""
    import math
    out = {k: v for k, v in series.items() if not k.startswith("wind_")}
    uv = lambda spd, d: (-spd * math.sin(math.radians(d)), -spd * math.cos(math.radians(d)))
    get = lambda name: series.get(name) or {}
    s500, d500, s10, d10 = get("wind_speed_500hPa"), get("wind_direction_500hPa"), get("wind_speed_10m"), get("wind_direction_10m")
    s850, d850 = get("wind_speed_850hPa"), get("wind_direction_850hPa")
    shear, north = {}, {}
    for t in s500:
        if t in d500 and t in s10 and t in d10:
            u1, v1 = uv(s10[t], d10[t])
            u2, v2 = uv(s500[t], d500[t])
            shear[t] = math.hypot(u2 - u1, v2 - v1)
    for t in s850:
        if t in d850:
            north[t] = -uv(s850[t], d850[t])[1]          # positive when the wind blows from the north
    if shear:
        out["shear_kmh"] = shear
    if north:
        out["north_flow_kmh"] = north
    return out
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
    for attempt in range(6):          # IEM answers 429 when busy; wait and retry
      r = session.get(IEM_URL, timeout=300, params={
        "station": AIRPORT["station"], "data": "wxcodes", "tz": "Etc/UTC", "format": "onlycomma",
        "latlon": "no", "missing": "M", "report_type": [3, 4],
        "year1": start.year, "month1": start.month, "day1": start.day,
        "year2": end.year, "month2": end.month, "day2": end.day})
      if r.status_code != 429:
          break
      time.sleep(30 * (attempt + 1))
    r.raise_for_status()
    return parse_metar_csv(r.text)


# ---------- forecasts ----------

CHUNK_DAYS = 122         # longer requests to Open-Meteo's archives often time out


def get_archive(session, url, params, tries=7):
    """Open-Meteo's archives answer 429 when busy and sometimes hang: wait and ask again."""
    for attempt in range(tries):
        last = attempt == tries - 1
        try:
            r = session.get(url, params=params, timeout=90)
            if r.status_code != 429 and r.status_code < 500 or last:
                r.raise_for_status()
                return r
        except (requests.ConnectionError, requests.Timeout):
            if last:
                raise
        time.sleep(20 * (attempt + 1))


def fetch_model(model, lead, start, end, session, extra=False):
    """Hourly forecast values for one model and lead, as {variable: {hour: value}}.
    extra: also the predictor's extra ingredients (derived into shear and northerly flow)."""
    names = VARS + (EXTRA_SHORT.get(model, []) if extra and lead == "short" else [])
    out = defaultdict(dict)
    chunk = start
    while chunk <= end:
        chunk_end = min(chunk + timedelta(days=CHUNK_DAYS - 1), end)
        suffix = "" if lead == "short" else "_previous_day1"
        url = HIST_URL if lead == "short" else PREV_URL
        params = {"latitude": AIRPORT["lat"], "longitude": AIRPORT["lon"], "timezone": "UTC",
                  "models": model, "start_date": chunk.isoformat(), "end_date": chunk_end.isoformat(),
                  "hourly": ",".join(v + suffix for v in names)}
        r = get_archive(session, url, params)
        hourly = r.json()["hourly"]
        times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in hourly["time"]]
        for v in names:
            for t, x in zip(times, hourly.get(v + suffix) or []):
                if x is not None:
                    out[v][t] = x
        chunk = chunk_end + timedelta(days=1)
    return derive(out) if extra and lead == "short" else out


# Area check: four points about 50 km north, south, east and west. Models often put a storm tens of km off,
# so "a storm in the area" is a fairer question for them than "a storm exactly here".
AREA = [(0.45, 0.0), (-0.45, 0.0), (0.0, 0.55), (0.0, -0.55)]


def area_points(lat, lon):
    return [(round(lat + a, 2), round(lon + b, 2)) for a, b in AREA]


def merge_windows(per_point):
    """Area windows: the stormiest value of each ingredient over the points."""
    out = {}
    for windows in per_point:
        for t, w in windows.items():
            o = out.setdefault(t, {"cape": None, "lifted_index": None, "precipitation": 0.0, "weather_code": None})
            for k, pick in (("cape", max), ("weather_code", max), ("lifted_index", min)):
                if w.get(k) is not None:
                    o[k] = w[k] if o[k] is None else pick(o[k], w[k])
            o["precipitation"] = max(o["precipitation"], w.get("precipitation") or 0.0)
    return out


def parse_points(js, names, suffix=""):
    """Open-Meteo answers a list for several points; one hourly series per point."""
    out = []
    for item in js if isinstance(js, list) else [js]:
        hourly = item["hourly"]
        times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in hourly["time"]]
        out.append({v: {t: x for t, x in zip(times, hourly.get(v + suffix) or []) if x is not None} for v in names})
    return out


def fetch_area(model, lead, start, end, session):
    """Area windows (see AREA) for one model and lead, from the archives."""
    pts = area_points(AIRPORT["lat"], AIRPORT["lon"])
    per_point = [defaultdict(dict) for _ in pts]
    suffix = "" if lead == "short" else "_previous_day1"
    url = HIST_URL if lead == "short" else PREV_URL
    chunk = start
    while chunk <= end:
        chunk_end = min(chunk + timedelta(days=CHUNK_DAYS - 1), end)
        params = {"latitude": ",".join(str(a) for a, _ in pts), "longitude": ",".join(str(b) for _, b in pts),
                  "timezone": "UTC", "models": model, "start_date": chunk.isoformat(),
                  "end_date": chunk_end.isoformat(), "hourly": ",".join(v + suffix for v in VARS)}
        r = get_archive(session, url, params)
        for acc, series in zip(per_point, parse_points(r.json(), VARS, suffix)):
            for v, vals in series.items():
                acc[v].update(vals)
        chunk = chunk_end + timedelta(days=1)
    return merge_windows([windows_from_hourly(p) for p in per_point])


def windows_from_hourly(series):
    """Summarise hourly values into 3-hour windows: max CAPE, min lifted index, total rain, max weather code."""
    agg = defaultdict(lambda: {"cape": None, "lifted_index": None, "precipitation": 0.0, "weather_code": None})
    for v, values in series.items():
        for t, x in values.items():
            w = agg[window_of(t)]
            if v == "precipitation":
                w[v] += x
            elif v in ("lifted_index", "convective_inhibition"):
                w[v] = x if w.get(v) is None else min(w[v], x)
            else:
                w[v] = x if w.get(v) is None else max(w[v], x)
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


def onsets(hours, gap_h=6):
    """First thunder hour of each episode (no thunder in the `gap_h` hours before)."""
    out, last = [], None
    for t in sorted(hours):
        if last is None or t - last > timedelta(hours=gap_h):
            out.append(t)
        last = t
    return out


def upstream_lead(start, end, session):
    """How often thunder at upstream airports came 1 to 12 h before thunder at Carrasco, and how often not."""
    from .upstream import STATIONS, fetch_rows
    thunder = defaultdict(set)
    chunk = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    stop = datetime(end.year, end.month, end.day, 23, 59, tzinfo=timezone.utc)
    while chunk < stop:
        chunk_end = min(chunk + timedelta(days=183), stop)
        for r in fetch_rows(chunk, chunk_end, session, retries=5):
            if "TS" in r["wx"]:
                thunder[r["station"]].add(r["t"].replace(minute=0))
        chunk = chunk_end
    home = onsets(thunder.pop("SUMU", set()))
    before = lambda st_hours, t: [h for h in st_hours if timedelta(hours=1) <= t - h <= timedelta(hours=12)]

    rows, all_up = [], set()
    for st, hours in thunder.items():
        st_onsets = onsets(hours)
        warned = [t for t in home if before(hours, t)]
        followed = [o for o in st_onsets if any(timedelta(0) <= t - o <= timedelta(hours=12) for t in home)]
        rows.append({"station": st, "name": STATIONS.get(st, st), "episodes": len(st_onsets),
                     "carrasco_warned": len(warned) / len(home) if home else 0,
                     "followed_by_carrasco": len(followed) / len(st_onsets) if st_onsets else 0})
        all_up |= hours
    leads = sorted((t - min(before(all_up, t))).total_seconds() / 3600 for t in home if before(all_up, t))
    return {"carrasco_storms": len(home), "warned_by_any": len(leads) / len(home) if home else 0,
            "median_lead_h": leads[len(leads) // 2] if leads else None, "stations": rows}


def upstream_report(u):
    lines = ["## Upstream airports: thunder 1 to 12 h before Carrasco", "",
             f"Of {u['carrasco_storms']} storms at Carrasco, {u['warned_by_any']:.0%} had thunder at one of these airports "
             f"1 to 12 h earlier (median head start {u['median_lead_h'] or 0:.1f} h).", "",
             "| Airport | Thunder episodes | Carrasco storms it preceded | Its episodes followed by Carrasco thunder |",
             "| --- | --- | --- | --- |"]
    for r in sorted(u["stations"], key=lambda r: -r["carrasco_warned"]):
        lines.append(f"| {r['name']} ({r['station']}) | {r['episodes']} | {r['carrasco_warned']:.0%} | "
                     f"{r['followed_by_carrasco']:.0%} |")
    return "\n".join(lines) + "\n"


def added_model_report(model_windows_by_lead, storms, windows, rules, base):
    """For each candidate: the live rule with the current models, then with that candidate added."""
    lines = ["## Adding one more model to the current three (live rule, any 1 model)", "",
             "| Lead | Models | Hit rate | False alarms | CSI |", "| --- | --- | --- | --- | --- |"]
    out = {}
    for lead, mw in model_windows_by_lead.items():
        rule = rules[lead]
        def run(names):
            counts = defaultdict(int)
            for n in names:
                for w, vals in mw[n].items():
                    if rule_fires(vals, rule):
                        counts[w] += 1
            return score({w for w in counts}, storms, windows)
        have = [m for m in base if m in mw]
        ref = run(have)
        out[lead] = {"current": ref}
        lines.append(f"| {lead} | current three | {ref['pod']:.0%} | {ref['far']:.0%} | {ref['csi']:.2f} |")
        for c in [m for m in mw if m not in base]:
            r = run(have + [c])
            out[lead][c] = r
            lines.append(f"| {lead} | + {c} | {r['pod']:.0%} | {r['far']:.0%} | {r['csi']:.2f} |")
    return "\n".join(lines) + "\n", out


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
    ap.add_argument("--candidates", action="store_true", help="also score the candidate models")
    ap.add_argument("--skip-upstream", action="store_true", help="reuse the saved upstream airport results")
    args = ap.parse_args(argv)
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    s = requests.Session()
    s.headers["User-Agent"] = "stormwatch-replay"

    storms, windows = fetch_truth(start, end, s)
    all_results, per_model, by_lead = {}, {"short": {}, "day1": {}}, {}
    for lead in ("short", "day1"):
        model_windows = {}
        for m in MODELS + (CANDIDATES if args.candidates else []):
            try:
                model_windows[m] = windows_from_hourly(fetch_model(m, lead, start, end, s))
                print(f"{lead} {m}: {len(model_windows[m])} windows", flush=True)
            except requests.RequestException as e:
                print(f"{lead} {m}: failed ({e})")
        live = {m: w for m, w in model_windows.items() if m in MODELS}
        by_lead[lead] = model_windows
        all_results[lead] = [r for k in (1, 2, 3) if k <= len(live)
                             for r in evaluate(live, storms, windows, k)]
        for m, mw in model_windows.items():
            coverage = {v: sum(1 for w in mw.values() if w[v] is not None) for v in ("cape", "lifted_index", "weather_code")}
            per_model[lead][m] = {"windows": len(mw), "coverage": coverage,
                                  "results": evaluate({m: mw}, storms, windows, 1)}

    args.out.mkdir(parents=True, exist_ok=True)
    saved = args.out / "upstream.json"
    if args.skip_upstream and saved.exists() and json.loads(saved.read_text()):
        upstream = json.loads(saved.read_text())
        up_text = "\n" + upstream_report(upstream)
    else:
        try:
            upstream = upstream_lead(start, end, s)
            up_text = "\n" + upstream_report(upstream)
        except requests.RequestException as e:
            upstream, up_text = None, f"\nUpstream replay failed: {e}\n"
    added_text, added = "", None
    if args.candidates:
        from .config import Config
        cfg = Config()
        added_text, added = added_model_report(by_lead, storms, windows,
                                               {"short": cfg.ingredients_short, "day1": cfg.ingredients_day1}, MODELS)
        (args.out / "candidates.json").write_text(json.dumps(added, indent=1))
    (args.out / "replay.md").write_text(report(all_results, storms, windows, start, end)
                                        + model_report(per_model) + added_text + up_text)
    (args.out / "upstream.json").write_text(json.dumps(upstream, indent=1))
    (args.out / "replay.json").write_text(json.dumps(all_results, indent=1))
    print((args.out / "replay.md").read_text())


if __name__ == "__main__":
    main()
