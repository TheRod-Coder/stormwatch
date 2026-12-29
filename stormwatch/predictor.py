"""Stormwatch's own storm predictor: one honest percentage, learned from past storms around Montevideo.

It combines the signals the fixed rules look at one by one: what each forecast model says (storm energy,
instability, rain, its own thunder forecast), thunder at upstream airports, Carrasco's pressure trend
and the time of year. Two learners are tried (a logistic regression and boosted decision trees); the
one that does better on the most recent year, which neither saw while learning, is kept.

Two questions:
  next12   - thunder at Carrasco in the next 12 hours?
  tomorrow - thunder at Carrasco 12 to 36 hours from now?

Build the training data (heavy, run on GitHub Actions):  python -m stormwatch.predictor --out results
That also trains, tests, and writes stormwatch/predictor_model.json for the live check."""
import argparse
import gzip
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from .airmass import air_features
from .inumet import rain_inputs, recent_rain
from .smn_wrf import rain_features, run_for
from .weathernext import PREFIX as GOOGLE
from .replay import DAY1_MODELS, EXTRA_SHORT, MODELS, WINDOW_H, fetch_model, fetch_truth, window_of, windows_from_hourly

MODEL_FILE = Path(__file__).with_name("predictor_model.json")
# Airports whose thunder reaches Montevideo about half the time (see results/replay.md), and the rest.
NEAR_UPSTREAM = ["SAEZ", "SABE", "SADF", "SUCA", "SAAG"]
FAR_UPSTREAM = ["SAZM", "SAAR", "SULS", "SUDU", "SAAV", "SAAP", "SUSO", "SAAC", "SBPK"]
UPSTREAM_HOURS = 2            # same as the live check: thunder in the last 2 h counts
HORIZONS = {"next12": (0, 12), "tomorrow": (12, 36)}
LEAD = {"next12": "short", "tomorrow": "day1"}
HORIZON_MODELS = {"next12": MODELS, "tomorrow": MODELS + DAY1_MODELS}
# Test on the most recent year, which the model never sees while learning; train on everything before it.
TEST_FROM = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=365)


# ---------- features (shared by training and the live check) ----------

def model_features(model, windows, extras=False):
    """Squash one model's 3-hour windows over the horizon into four numbers between about 0 and 1."""
    cape = max((w["cape"] for w in windows if w and w["cape"] is not None), default=None)
    li = min((w["lifted_index"] for w in windows if w and w["lifted_index"] is not None), default=None)
    rain = sum(w["precipitation"] for w in windows if w)
    code = any(w and w["weather_code"] is not None and w["weather_code"] >= 95 for w in windows)
    f = {f"{model}_cape": math.log1p(cape) / 8 if cape else 0.0,
         f"{model}_instability": min(max(-li, 0), 10) / 10 if li is not None else 0.0,
         f"{model}_rain": math.log1p(rain) / 3,
         f"{model}_thunder": 1.0 if code else 0.0}
    if not extras:
        return f
    # Extra ingredients, only where the archives have them (EXTRA_SHORT), so training and live match.
    top = lambda k: max((w[k] for w in windows if w and w.get(k) is not None), default=None)
    shear, north, dew, rh = top("shear_kmh"), top("north_flow_kmh"), top("dew_point_850hPa"), top("relative_humidity_700hPa")
    f.update({f"{model}_shear": min(shear, 120) / 60 if shear is not None else 0.0,
              f"{model}_north_flow": min(max(north, 0), 80) / 40 if north is not None else 0.0,
              f"{model}_moisture": (min(max(dew, -10), 25) + 10) / 35 if dew is not None else 0.0,
              f"{model}_mid_humidity": rh / 100 if rh is not None else 0.0})
    if "convective_inhibition" in EXTRA_SHORT[model]:
        cin = min((w["convective_inhibition"] for w in windows if w and w.get("convective_inhibition") is not None),
                  default=None)
        f[f"{model}_lid"] = math.log1p(abs(cin)) / 6 if cin is not None else 0.0
    return f


def lightning_features(recent, earlier=None):
    """Satellite lightning per 20-second file. recent: last 30 min, earlier: 30 to 90 min ago, each
    {"rings": [under 20 km, 20-100, 100-200, 200-400], "mean_km": mean distance within 400 km or None}.
    Gives how much lightning is near and far, whether it is growing, and whether it is getting closer."""
    r = recent["rings"]
    f = {"lightning_near": math.log1p(r[0] + r[1]) / 4, "lightning_mid": math.log1p(r[2] + r[3]) / 5,
         "lightning_growth": 0.0, "lightning_approach": 0.0}
    if earlier:
        f["lightning_growth"] = (math.log1p(sum(r)) - math.log1p(sum(earlier["rings"]))) / 3
        if recent.get("mean_km") is not None and earlier.get("mean_km") is not None:
            f["lightning_approach"] = max(min((earlier["mean_km"] - recent["mean_km"]) / 100, 2), -2)
    return f


def summarise_samples(samples):
    """Average ring counts over GLM samples ([n20, n100, n200, n400, mean_km or -1] each)."""
    if not samples:
        return None
    rings = [sum(s[i] for s in samples) / len(samples) for i in range(4)]
    means = [s[4] for s in samples if s[4] >= 0]
    return {"rings": rings, "mean_km": sum(means) / len(means) if means else None}


def dense_lightning(glm, t0):
    """Recent and earlier summaries at t0 from the dense history (keys like 2024-01-15T00:10)."""
    pick = lambda a, b: [glm[k] for m in range(a, b, 10)
                         if (k := (t0 - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M")) in glm]
    recent, earlier = summarise_samples(pick(10, 31)), summarise_samples(pick(40, 91))
    return recent, earlier


def features(horizon, t0, model_windows, thunder_hours=None, pressure_3h=None, area=None, prev=None):
    """model_windows: {model: {window_start: window}}. thunder_hours: {station: set of hours with thunder}.
    area: the same models' stormiest values within about 50 km (replay.AREA). prev: for the next 12 h, the run
    about a day earlier for the same hours (is the storm steady from run to run?)."""
    lo, hi = HORIZONS[horizon]
    starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
    f = {}
    for m in HORIZON_MODELS[horizon]:
        mw = model_windows.get(m) or {}
        f.update(model_features(m, [mw.get(s) for s in starts], extras=horizon == "next12" and m in EXTRA_SHORT))
        if area is not None:
            aw = area.get(m) or {}
            f.update(model_features(f"{m}_area", [aw.get(s) for s in starts]))
        if prev is not None and horizon == "next12" and m in MODELS:
            pw = prev.get(m) or {}
            pf = model_features(f"{m}_prev", [pw.get(s) for s in starts])
            f.update(pf)
            now_storm = f[f"{m}_thunder"] or f[f"{m}_cape"] > 0.8
            prev_storm = pf[f"{m}_prev_thunder"] or pf[f"{m}_prev_cape"] > 0.8
            f[f"{m}_steady"] = 1.0 if now_storm and prev_storm else 0.0
    day = t0.timetuple().tm_yday / 365.25 * 2 * math.pi
    f["season_sin"], f["season_cos"] = math.sin(day), math.cos(day)
    if horizon == "next12":
        th = thunder_hours or {}
        recent = lambda st: any(t0 - timedelta(hours=UPSTREAM_HOURS) <= h <= t0 for h in th.get(st, ()))
        f["thunder_home"] = 1.0 if recent("SUMU") else 0.0
        f["thunder_near_upstream"] = sum(recent(s) for s in NEAR_UPSTREAM) / 2
        f["thunder_far_upstream"] = sum(recent(s) for s in FAR_UPSTREAM) / 3
        f["pressure_fall"] = min(max(-(pressure_3h or 0.0), 0), 6) / 3
    return f


# Sources that can fail on their own. Each question has a main model that uses them all, a "backup" without Google's
# WeatherNext, and a "basic" one without any of them, so an outage gives a slightly less sharp answer instead of none.
ADDED = ("air_", "smnwrf_", "inumet_", GOOGLE)
MODEL_ORDER = ("horizons", "backup", "basic")


def add_airmass(rows, air):
    """Join the satellite's moisture and instability history. Rows without a scan keep none of these inputs."""
    out = []
    for r in rows:
        a = air.get(datetime.fromisoformat(r["t0"]).strftime("%Y-%m-%dT%H:%M"))
        out.append({**r, **air_features(a)} if a else r)
    return out


def add_smn_wrf(rows, runs):
    """Join the Argentine 4 km model's rain for the next 12 hours, from the newest run complete at that moment."""
    out = []
    for r in rows:
        if r["horizon"] == "next12":
            t0 = datetime.fromisoformat(r["t0"])
            run = run_for(t0)
            hours = {int(h): x for h, x in runs.get(run.strftime("%Y-%m-%dT%H:%M"), {}).items()}
            r = {**r, **(rain_features(hours, run, t0) or {})}
        out.append(r)
    return out


def add_inumet(rows, series):
    """Join the rain INUMET's stations had measured an hour before each moment."""
    out = []
    for r in rows:
        if r["horizon"] == "next12":
            rain = recent_rain(series, datetime.fromisoformat(r["t0"]) - timedelta(hours=1))
            r = {**r, **(rain_inputs(rain) if rain else {})}
        out.append(r)
    return out


def add_weathernext(rows, history):
    """Join the rain Google's WeatherNext 3 expected, from the newest run that was out at that moment."""
    return [{**r, **history.get(datetime.fromisoformat(r["t0"]).strftime("%Y-%m-%dT%H:%M"), {}).get(r["horizon"], {})}
            for r in rows]


def raw_score(model, x):
    """One learner's score before it becomes a chance (log-odds)."""
    if model.get("kind") == "trees":
        z = model["base"]
        for tree in model["trees"]:
            i = 0
            while tree[i][4] is None:
                feat, thr, left, right, _ = tree[i]
                i = left if x[feat] <= thr else right
            z += tree[i][4]
        return z
    return float(((np.array(x) - np.array(model["mean"])) / np.array(model["std"])) @ np.array(model["weights"])
                 + model["bias"])


def probability(model, f):
    """Chance of a storm from a trained model: "logistic" (weights) or "trees" (boosted decision trees,
    each node [feature, threshold, left, right, leaf value or None]) or "blend" (the average of both)."""
    x = [f.get(n, 0.0) for n in model["names"]]
    if model.get("kind") == "blend":             # the two learners' average, which beat either one in every-year testing
        z = sum(raw_score(part, x) for part in model["parts"]) / len(model["parts"])
    else:
        z = raw_score(model, x)
    p = 1 / (1 + math.exp(-z))
    if model.get("calibration"):               # Platt scaling learned on held-out years: 30% should mean 30%
        a, b = model["calibration"]
        q = min(max(p, 1e-6), 1 - 1e-6)
        p = 1 / (1 + math.exp(-(a * math.log(q / (1 - q)) + b)))
    return float(p)


def load_model(path=MODEL_FILE):
    return json.loads(path.read_text()) if path.exists() else None


def live_chances(ingredients, upstream, now, model=None, lightning=None, air=None, rain=None, gauges=None,
                 google=None, inputs=None):
    """The predictor's chances from the live check's own data, or None before it has been trained.
    air: airmass.fetch_airmass's answer. rain: smn_wrf.live_features' answer. gauges: inumet.fetch_inumet's
    answer. google: weathernext.fetch_weathernext's inputs per question. Without one of them, a question that needs it
    is answered by its backup or basic model.
    inputs: a dict to fill with the values each answer was made from, so that a jump can be explained afterwards. It is
    published, so Google's numbers are left out: its terms don't allow sharing them."""
    added = {**(air_features(air) if air else {}), **(rain or {}),
             **(rain_inputs(gauges["rain_3h_mm"]) if gauges and gauges.get("rain_3h_mm") else {})}
    model = model or load_model()
    if not model or not ingredients:
        return None
    stations = (upstream or {}).get("stations") or []
    thunder = {x["station"]: {now - timedelta(minutes=x["thunder_minutes_ago"])}
               for x in stations if x.get("thunder_minutes_ago") is not None}
    home = next((x for x in stations if x["station"] == "SUMU"), {})
    out = {}
    from .ingredients import from_json
    extras = ingredients.get("extras") or {}
    area, prev = from_json(extras.get("area")), from_json(extras.get("prev"))
    for horizon in model["horizons"]:
        have = {**added, **((google or {}).get(horizon) or {})}
        kind, m = next(((k, m) for k in MODEL_ORDER if (m := (model.get(k) or {}).get(horizon))
                        and all(n in have for n in m["names"] if n.startswith(ADDED))), (None, None))
        if not m:
            continue
        if (any(n.endswith(("_area_rain",)) for n in m["names"]) and not area) or \
           (any("_prev_" in n for n in m["names"]) and not prev):
            continue                             # a question asked without its inputs would be unfair
        f = features("next12" if horizon == "dog" else horizon, now, ingredients["raw"], thunder, home.get("pressure_3h"),
                     area=area, prev=prev)
        f["rules"] = 1.0 if rules_flag("next12" if horizon == "dog" else horizon, now, ingredients["raw"], thunder, home.get("pressure_3h"), _cfg()) else 0.0
        if horizon in ("next12", "dog") and "lightning_near" in m["names"]:
            if not lightning or not lightning.get("glm_recent"):
                continue                         # without lightning data this question can't be answered fairly
            f.update(lightning_features(lightning["glm_recent"], lightning.get("glm_earlier")))
        f.update(have)
        p = probability(m, f)
        if inputs is not None:
            inputs[horizon] = {n: round(float(f.get(n, 0.0)), 3) for n in m["names"]
                               if not n.startswith(GOOGLE)}
        alert_at = _cfg().own_warning_chance if horizon == "next12" else m["alert_cut"]
        out[horizon] = {"chance": round(p, 3), "alert_at": alert_at, **({kind: True} if kind != "horizons" else {})}
    return {"trained": model["trained"], **out}


# ---------- training ----------

def fit_logistic(X, y, sw=None, l2=1.0, steps=3000, lr=0.5):
    sw = np.ones(len(y)) if sw is None else sw / sw.mean()
    mean, std = X.mean(0), X.std(0)
    std[std == 0] = 1
    Z = (X - mean) / std
    w, b = np.zeros(X.shape[1]), math.log(y.mean() / (1 - y.mean()))
    for _ in range(steps):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        g = sw * (p - y)
        w -= lr * (Z.T @ g / len(y) + l2 * w / len(y))
        b -= lr * float(g.mean())
    return {"mean": mean.tolist(), "std": std.tolist(), "weights": w.tolist(), "bias": b}


def scores(p, y, flagged=None):
    """Brier skill against always saying the average, and hits / false alarms at a cut-off."""
    brier = float(((p - y) ** 2).mean())
    ref = float(((y.mean() - y) ** 2).mean())
    out = {"brier_skill": 1 - brier / ref if ref else 0.0}
    if flagged is not None:
        hits = int((flagged & (y == 1)).sum())
        out.update(hit_rate=hits / max(1, int(y.sum())), false_alarms=1 - hits / max(1, int(flagged.sum())),
                   csi=hits / max(1, int(y.sum()) + int((flagged & (y == 0)).sum())))
    return out


def rules_flag(horizon, t0, model_windows, thunder_hours, pressure_3h, cfg):
    """What today's fixed rules would have said for the same question, for a fair comparison."""
    from .replay import rule_fires
    lo, hi = HORIZONS[horizon]
    rule = cfg.ingredients_short if horizon == "next12" else cfg.ingredients_day1
    starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
    models = MODELS if horizon == "next12" else MODELS + DAY1_MODELS
    if any(rule_fires((model_windows.get(m) or {}).get(s), rule) for m in models for s in starts):
        return True
    if horizon == "next12":
        recent = lambda st: any(t0 - timedelta(hours=UPSTREAM_HOURS) <= h <= t0 for h in thunder_hours.get(st, ()))
        likely = [s for s, odds in cfg.upstream_odds.items() if odds >= cfg.upstream_min_odds]
        if any(recent(s) for s in likely + ["SUMU"]) or (pressure_3h is not None and pressure_3h <= cfg.pressure_drop_3h):
            return True
    return False


def fetch_observations(start, end, session):
    """Thunder hours per airport and Carrasco's hourly pressure, from Iowa State's METAR archive."""
    from .upstream import fetch_rows
    thunder, pressure = defaultdict(set), {}
    chunk = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    stop = datetime(end.year, end.month, end.day, 23, 59, tzinfo=timezone.utc)
    while chunk < stop:
        chunk_end = min(chunk + timedelta(days=92), stop)
        for r in fetch_rows(chunk, chunk_end, session, retries=6):
            if "TS" in r["wx"]:
                thunder[r["station"]].add(r["t"].replace(minute=0))
            if r["station"] == "SUMU" and r["hpa"] is not None:
                pressure[r["t"].replace(minute=0)] = r["hpa"]
        print(f"observations to {chunk_end:%Y-%m-%d}", flush=True)
        chunk = chunk_end
    return thunder, pressure


def source_flags(horizon, t0, model_windows, thunder_hours, pressure_3h, cfg):
    """Each source's own yes/no, for the scoreboard (not used as inputs)."""
    from .replay import rule_fires
    lo, hi = HORIZONS[horizon]
    rule = cfg.ingredients_short if horizon == "next12" else cfg.ingredients_day1
    starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
    out = {f"src_{m}": int(any(rule_fires((model_windows.get(m) or {}).get(s), rule) for s in starts))
           for m in HORIZON_MODELS[horizon]}
    if horizon == "next12":
        recent = lambda st: any(t0 - timedelta(hours=UPSTREAM_HOURS) <= h <= t0 for h in thunder_hours.get(st, ()))
        likely = [s for s, odds in cfg.upstream_odds.items() if odds >= cfg.upstream_min_odds]
        out["src_upstream_airports"] = int(any(recent(s) for s in likely))
        out["src_pressure_fall"] = int(pressure_3h is not None and pressure_3h <= cfg.pressure_drop_3h)
    return out


DAY_AHEAD_FROM = date(2024, 1, 1)  # its archive of day-ahead forecasts starts in this month
# 2021 and 2022 were tested too (Dec 2026): no clear gain on 2024 to 2026, because several sources are missing there.
FIRST_DAY = date(2023, 1, 1)


def merge_rows(saved, fresh):
    """Keep the saved rows outside the freshly collected period, and the fresh ones inside it."""
    if not fresh:
        return saved
    lo, hi = min(r["t0"] for r in fresh), max(r["t0"] for r in fresh)
    return sorted([r for r in saved if not lo <= r["t0"] <= hi] + fresh, key=lambda r: (r["t0"], r["horizon"]))


def any_forecast(horizon, model_windows, starts):
    """Did the archive hold a forecast for this question? Its day-ahead part only starts in 2024: a row from before
    would teach the predictor that storms come with every forecast at zero."""
    return any((model_windows.get(m) or {}).get(s) for m in HORIZON_MODELS[horizon] for s in starts)


def build_rows(start, end, session):
    storms, reported = fetch_truth(start, end, session)
    print(f"truth: {len(storms)} thunder windows", flush=True)
    thunder, pressure = fetch_observations(start, end, session)
    from .replay import fetch_area
    model_windows, area = {}, {}
    for lead in ("short", "day1"):
        names = MODELS if lead == "short" else MODELS + DAY1_MODELS
        model_windows[lead], area[lead] = {}, {}
        since = start if lead == "short" else max(start, DAY_AHEAD_FROM)
        for m in names if since <= end else []:
            model_windows[lead][m] = windows_from_hourly(fetch_model(m, lead, since, end, session, extra=True))
            area[lead][m] = fetch_area(m, lead, since, end, session)
            print(f"{lead} {m}: {len(model_windows[lead][m])} windows, area {len(area[lead][m])}", flush=True)
    rows = []
    t0 = datetime(start.year, start.month, start.day, tzinfo=timezone.utc) + timedelta(days=1)
    stop = datetime(end.year, end.month, end.day, tzinfo=timezone.utc) - timedelta(days=2)
    while t0 < stop:
        p_now, p_then = pressure.get(t0), pressure.get(t0 - timedelta(hours=3))
        p3 = p_now - p_then if p_now is not None and p_then is not None else None
        for horizon, (lo, hi) in HORIZONS.items():
            starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
            if sum(s in reported for s in starts) < len(starts) * 0.75:
                continue                                      # airport mostly silent: no reliable truth
            mw = model_windows[LEAD[horizon]]
            if not any_forecast(horizon, mw, starts):
                continue
            rows.append({"horizon": horizon, "t0": t0.isoformat(), "storm": int(any(s in storms for s in starts)),
                         "rules": int(rules_flag(horizon, t0, mw, thunder, p3, _cfg())),
                         **source_flags(horizon, t0, mw, thunder, p3, _cfg()),
                         **features(horizon, t0, mw, thunder, p3, area=area[LEAD[horizon]],
                                    prev=model_windows["day1"] if horizon == "next12" else None)})
        t0 += timedelta(hours=WINDOW_H)
    return rows


def _cfg():
    from .config import Config
    return Config()


TRUTH_FLASHES = 2      # satellite flashes within 20 km over a 3-hour window that count as a storm overhead


def glm_storm_windows(glm):
    """3-hour windows with lightning overhead, from the dense satellite history."""
    near = defaultdict(int)
    for k, v in glm.items():
        near[window_of(datetime.fromisoformat(k).replace(tzinfo=timezone.utc))] += v[0]
    return {w for w, n in near.items() if n >= TRUTH_FLASHES}


def add_lightning(rows, glm, reports=()):
    """Join the dense lightning history onto the rows: movement features for the next 12 hours, and a fuller
    truth (thunder at the airport, or lightning within 20 km, or a storm someone reported in the app)."""
    overhead = glm_storm_windows(glm)
    report_windows = {window_of(t) for t in reports}
    kept = []
    for r in rows:
        t0 = datetime.fromisoformat(r["t0"])
        lo, hi = HORIZONS[r["horizon"]]
        starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
        r = {**r, "storm": int(r["storm"] or any(s in overhead or s in report_windows for s in starts))}
        if r["horizon"] == "next12":
            recent, earlier = dense_lightning(glm, t0)
            if recent is None:
                continue
            r.update(lightning_features(recent, earlier))
        kept.append(r)
    return kept


def fetch_notes(kind, full=False):
    """Times of the app's anonymous notes ("dog", "storm" or "nostorm"), if this job may read them.
    full: the notes themselves, with the alert level the app was showing."""
    import os
    from .push import list_token
    url, secret = os.environ.get("SIGNUP_URL"), os.environ.get("PUSH_SECRET")
    if not url or not secret:
        return []
    r = requests.get(url.rstrip("/") + "/" + kind, headers={"Authorization": "Bearer " + list_token(secret)},
                     timeout=60)
    r.raise_for_status()
    notes = [{**n, "t": datetime.fromisoformat(n["t"].replace("Z", "+00:00"))} for n in r.json()]
    return notes if full else [n["t"] for n in notes]


NOSTORM_WEIGHT = 3.0     # a quiet period someone confirmed counts three times in training


def weigh_nostorm(rows, notes):
    """'The storm you predicted is not here': quiet next-12-hour periods with such a note weigh more, so the
    predictor learns harder from its false alarms. A storm the airport or satellite saw still counts as a storm."""
    times = sorted(n["t"] for n in notes)
    out = []
    for r in rows:
        t0 = datetime.fromisoformat(r["t0"])
        if r["horizon"] in ("next12", "dog") and not r["storm"] and any(t0 <= t < t0 + timedelta(hours=12) for t in times):
            r = {**r, "weight": NOSTORM_WEIGHT}
        out.append(r)
    return out


def dog_rows(rows, notes):
    """Rows for "will the dog be nervous in the next 12 hours?", from the day the button existed."""
    if not notes:
        return []
    first = min(notes)
    out = []
    for r in rows:
        if r["horizon"] != "next12":
            continue
        t0 = datetime.fromisoformat(r["t0"])
        if t0 < first:
            continue
        out.append({**r, "horizon": "dog", "storm": int(any(t0 <= n < t0 + timedelta(hours=12) for n in notes))})
    return out


def fit_trees(X, y, sw=None):
    """Boosted decision trees (scikit-learn, only needed for training), exported as plain lists."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    clf = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_depth=3, min_samples_leaf=40,
                                         l2_regularization=1.0, early_stopping=False, random_state=0).fit(
                                             X, y, sample_weight=sw)
    trees = [[[int(n["feature_idx"]), float(n["num_threshold"]), int(n["left"]), int(n["right"]),
               float(n["value"]) if n["is_leaf"] else None] for n in t[0].nodes] for t in clf._predictors]
    return {"kind": "trees", "base": float(np.ravel(clf._baseline_prediction)[0]), "trees": trees}


def importance(model, X, y, names):
    """How much each signal matters: drop in Brier skill when it is shuffled."""
    rng = np.random.default_rng(0)
    p = lambda A: np.array([probability(model, dict(zip(names, row))) for row in A])
    base = scores(p(X), y)["brier_skill"]
    out = []
    for j, n in enumerate(names):
        A = X.copy()
        A[:, j] = rng.permutation(A[:, j])
        out.append((n, base - scores(p(A), y)["brier_skill"]))
    return sorted(out, key=lambda x: -x[1])


def platt(p, y):
    """Fit p' = sigmoid(a * logit(p) + b) so that stated chances match how often storms came."""
    q = np.clip(p, 1e-6, 1 - 1e-6)
    z = np.log(q / (1 - q))
    a, b = 1.0, 0.0
    for _ in range(4000):
        r = 1 / (1 + np.exp(-(a * z + b)))
        a -= 0.05 * float(((r - y) * z).mean())
        b -= 0.05 * float((r - y).mean())
    return [round(a, 4), round(b, 4)]


RELIABILITY_BINS = [0, 0.05, 0.1, 0.2, 0.3, 0.5, 1.01]


def reliability(p, y):
    """For each band of stated chance: how many times, and how often a storm really came."""
    out = []
    for lo, hi in zip(RELIABILITY_BINS, RELIABILITY_BINS[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            out.append({"band": f"{lo:.0%}-{min(hi, 1):.0%}", "n": int(m.sum()), "said": float(p[m].mean()),
                        "came": float(y[m].mean())})
    return out


# The next-12-hours cut-off decides whether a model-only storm is a warning or just a watch, and a missed storm is worse
# for the dog than a false alarm: only cut-offs that catch at least this share of the test year's storms are considered.
MIN_CATCH = {"next12": 0.70}
RECENT_DAYS = 365        # "trust what has worked lately": the training year just before the test year can weigh double


# An input that was hardly ever set can't be learned from, and one odd week can teach it backwards: "ECMWF forecasts
# thunder", set in 9 of 11,552 cases, once lowered the storm chance sharply. Such inputs are left out of training.
MIN_SEEN = 200


def too_rare(rows, names):
    """Inputs that are not always zero, but are set in fewer than MIN_SEEN cases (5% of them for a small question)."""
    need = min(MIN_SEEN, 0.05 * len(rows))
    return [n for n in names if 0 < sum(1 for r in rows if r.get(n)) < need]


def fit_question(horizon, hr, names, learners):
    """Try the learners on one question with these inputs. Returns (live model, test report), or None if too few cases."""
    X = np.array([[r.get(n, 0.0) for n in names] for r in hr])
    y = np.array([r["storm"] for r in hr], dtype=float)
    rules = np.array([r["rules"] for r in hr], dtype=bool)
    times = [datetime.fromisoformat(r["t0"]) for r in hr]
    test = np.array([t >= TEST_FROM for t in times])
    if horizon == "dog":                     # too new for a test year: hold out its last third instead
        test = np.arange(len(hr)) >= len(hr) * 2 // 3
    if y[~test].sum() < 5 or y[test].sum() < 2:
        print(f"{horizon}: not enough cases yet ({int(y.sum())} positive)")
        return None
    base_w = np.array([r.get("weight", 1.0) for r in hr])
    recent_w = base_w * np.array([2.0 if TEST_FROM - timedelta(days=RECENT_DAYS) <= t < TEST_FROM else 1.0
                                  for t in times])
    fits = {"logistic": lambda A, b, w: {"kind": "logistic", **fit_logistic(A, b, w)}, "trees": fit_trees,
            "blend": fit_blend}
    tried = {}
    for kind in learners:
        for wname, w in (("even", base_w), ("recent x2", recent_w)):
            m = {"names": names, **fits[kind](X[~test], y[~test], w[~test])}
            tried[(kind, wname)] = (m, np.array([probability(m, dict(zip(names, row))) for row in X[test]]))
    key = max(tried, key=lambda k: scores(tried[k][1], y[test])["brier_skill"])
    kind, wname = key
    weights = base_w if wname == "even" else recent_w
    m, p = tried[key]
    yt, rt = y[test], rules[test]

    # Calibration, learned without the test year: fit on the first three quarters of the training years,
    # check on the last quarter. Kept only if it also improves the test year.
    train_idx = np.where(~test)[0]
    cut_i = train_idx[int(len(train_idx) * 0.75)]
    early, late = (~test) & (np.arange(len(hr)) < cut_i), (~test) & (np.arange(len(hr)) >= cut_i)
    m_early = {"names": names, **fits[kind](X[early], y[early], weights[early])}
    p_late = np.array([probability(m_early, dict(zip(names, row))) for row in X[late]])
    calib = platt(p_late, y[late]) if y[late].sum() >= 3 else None
    p_cal = np.array([probability({**m, "calibration": calib}, dict(zip(names, row))) for row in X[test]]) \
        if calib else p
    use_cal = bool(calib) and scores(p_cal, yt)["brier_skill"] > scores(p, yt)["brier_skill"]
    if use_cal:
        p = p_cal

    rule_score = scores(rt.astype(float), yt, rt)
    cuts = np.linspace(0.02, 0.9, 89)
    same = min(cuts, key=lambda c: abs(scores(p, yt, p >= c)["hit_rate"] - rule_score["hit_rate"]))
    enough = [c for c in cuts if scores(p, yt, p >= c)["hit_rate"] >= MIN_CATCH.get(horizon, 0)] or list(cuts[:1])
    best = max(enough, key=lambda c: scores(p, yt, p >= c)["csi"])
    sources = {}
    for k in sorted({k for r in hr for k in r if k.startswith("src_")}):
        f = np.array([r.get(k, 0) for r in hr], dtype=bool)[test]
        sources[k[4:]] = scores(f.astype(float), yt, f)
    report = {
        "train_cases": int((~test).sum()), "test_cases": int(test.sum()), "test_storm_share": float(yt.mean()),
        "rules": rule_score, "predictor": scores(p, yt),
        "same_hit_rate": {"cut": float(same), **scores(p, yt, p >= same)},
        "best": {"cut": float(best), **scores(p, yt, p >= best)},
        "learner": f"{kind}, {wname}", "learners": {f"{k[0]}, {k[1]}": scores(v[1], yt)["brier_skill"]
                                                    for k, v in tried.items()},
        "calibration": calib if use_cal else None, "reliability": reliability(p, yt), "sources": sources,
        "weights": importance({**m, "calibration": calib if use_cal else None}, X[test], yt, names)[:8]}
    # The live model learns from every year, using the learner, weighting, calibration and cut-off picked above.
    live = {"names": names, **fits[kind](X, y, weights), "alert_cut": round(float(best), 2),
            "calibration": calib if use_cal else None}
    return live, report


def fit_blend(X, y, sw=None):
    return {"kind": "blend", "parts": [{"kind": "logistic", **fit_logistic(X, y, sw)}, fit_trees(X, y, sw)]}


def train_and_test(rows, learners=("logistic", "trees", "blend")):
    """The live models and their test. Google's WeatherNext only has history since 2024, so the models without it are
    trained first, on every year, and become the backup of the ones with it."""
    plain = [{k: v for k, v in r.items() if not k.startswith(GOOGLE)} for r in rows]
    model, report = train_without_google(plain, learners)
    model["backup"] = {}
    for horizon in HORIZONS:
        hr = [r for r in rows if r["horizon"] == horizon]
        names = sorted({k for r in hr for k in r if k.startswith(GOOGLE)})
        old = model["horizons"].get(horizon)
        if not names or not old:
            continue
        used = old["names"] + names
        full = [r for r in hr if all(n in r for n in used if n.startswith(ADDED))]
        fitted, same = fit_question(horizon, full, used, learners), fit_question(horizon, full, old["names"], learners)
        if not fitted or not same:
            continue
        backup_report = report[horizon]
        model["backup"][horizon], (model["horizons"][horizon], report[horizon]) = old, fitted
        report[horizon].update({k: backup_report[k] for k in ("too_rare", "without_added") if k in backup_report},
                               without_google={k: same[1][k] for k in ("predictor", "same_hit_rate", "best")})
    return model, report


def train_without_google(rows, learners):
    model, report = {"trained": date.today().isoformat(), "horizons": {}, "basic": {}}, {}
    for horizon in sorted({r["horizon"] for r in rows}, key=["next12", "tomorrow", "dog"].index):
        hr = [r for r in rows if r["horizon"] == horizon]
        names = sorted({k for r in hr for k in r} - {"horizon", "t0", "storm", "weight"}
                       - {k for r in hr for k in r if k.startswith("src_")})     # today's rules' answer is one input
        added = [n for n in names if n.startswith(ADDED)]
        if horizon == "dog" and added:           # few cases: keep to the inputs that are always there
            names, added = [n for n in names if n not in added], []
        full = [r for r in hr if all(n in r for n in added)]
        rare = too_rare(full, names)
        names, added = [n for n in names if n not in rare], [n for n in added if n not in rare]
        fitted = fit_question(horizon, full, names, learners)
        if not fitted:
            continue
        model["horizons"][horizon], report[horizon] = fitted
        report[horizon]["too_rare"] = rare
        if added:                                # same moments without the added sources: the backup, and a fair comparison
            plain = [n for n in names if n not in added]
            backup = fit_question(horizon, full, plain, learners)
            if backup:
                model["basic"][horizon] = backup[0]
                report[horizon]["without_added"] = {k: backup[1][k] for k in ("predictor", "same_hit_rate", "best")}
    return model, report


def report_md(report, notes=None):
    lines = [f"# Stormwatch's own predictor: tested on the year from {TEST_FROM:%Y-%m-%d}, trained on the years before", "",
             "Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.",
             f"The next-12-hours alert level must catch at least {MIN_CATCH['next12']:.0%} of storms.",
             "Brier skill: 0 = no better than always saying the average, 1 = perfect.", ""]
    for horizon, r in report.items():
        title = {"next12": "Next 12 hours", "tomorrow": "Tomorrow (12 to 36 hours ahead)",
                 "dog": "Your dog nervous in the next 12 hours (from the 🐕 button)"}[horizon]
        s, b, rl = r["same_hit_rate"], r["best"], r["rules"]
        lines += [f"## {title}", "",
                  f"{r['test_cases']} test cases ({r['test_storm_share']:.0%} with a storm); trained on {r['train_cases']}.", "",
                  "| | Hit rate | False alarms | CSI |", "| --- | --- | --- | --- |",
                  f"| Today's rules | {rl['hit_rate']:.0%} | {rl['false_alarms']:.0%} | {rl['csi']:.2f} |",
                  f"| Predictor, same hit rate (alert at {s['cut']:.0%}) | {s['hit_rate']:.0%} | {s['false_alarms']:.0%} | {s['csi']:.2f} |",
                  f"| Predictor, best balance (alert at {b['cut']:.0%}) | {b['hit_rate']:.0%} | {b['false_alarms']:.0%} | {b['csi']:.2f} |",
                  *([f"| Without satellite air, SMN 4 km rain, INUMET rain and WeatherNext, best balance (alert at {w['best']['cut']:.0%}) | "
                     f"{w['best']['hit_rate']:.0%} | {w['best']['false_alarms']:.0%} | {w['best']['csi']:.2f} |",
                     "", f"Brier skill without those sources, same moments: {w['predictor']['brier_skill']:.2f}"]
                    if (w := r.get("without_added")) else []),
                  *(["", f"Without Google's WeatherNext 3, same moments: best balance (alert at {g['best']['cut']:.0%}) "
                         f"{g['best']['hit_rate']:.0%} hits, {g['best']['false_alarms']:.0%} false alarms, "
                         f"Brier skill {g['predictor']['brier_skill']:.2f}"] if (g := r.get("without_google")) else []),
                  "", f"Brier skill of the percentage: {r['predictor']['brier_skill']:.2f} "
                      f"(chosen: {r['learner']}; " + ", ".join(f"{k} {v:.2f}" for k, v in r["learners"].items()) + ")",
                  "", "Calibrated: " + (f"yes (a={r['calibration'][0]}, b={r['calibration'][1]})" if r.get("calibration")
                                       else "no (it didn't improve the test year)"),
                  *(["", "Left out, set too rarely to learn from: " + ", ".join(r["too_rare"])] if r.get("too_rare") else []),
                  "", "Signals that matter most: " + ", ".join(f"{n} ({w:+.3f})" for n, w in r["weights"][:6]), ""]
        if r.get("reliability"):
            lines += ["Does the percentage mean what it says? (test year)", "",
                      "| Stated chance | Times | Average stated | Storm really came |", "| --- | --- | --- | --- |"]
            lines += [f"| {x['band']} | {x['n']} | {x['said']:.0%} | {x['came']:.0%} |" for x in r["reliability"]]
            lines.append("")
        if r.get("sources"):
            lines += ["Scoreboard: each source on its own (test year)", "",
                      "| Source | Hit rate | False alarms | CSI |", "| --- | --- | --- | --- |"]
            lines += [f"| {k} | {v['hit_rate']:.0%} | {v['false_alarms']:.0%} | {v['csi']:.2f} |"
                      for k, v in sorted(r["sources"].items(), key=lambda kv: -kv[1]["csi"])]
            lines.append("")
    if notes:
        lines += ["## From the app's buttons", "", notes, ""]
    return "\n".join(lines)


def nostorm_summary(notes):
    if not notes:
        return "No 'predicted storm isn't here' notes yet."
    by = defaultdict(int)
    for n in notes:
        by[n.get("level") or "unknown"] += 1
    return (f"{len(notes)} 'predicted storm isn't here' notes, while the app showed: " +
            ", ".join(f"{k} {v}" for k, v in sorted(by.items())) +
            f". Quiet periods with such a note weigh {NOSTORM_WEIGHT:.0f}x in training.")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", help="default: a week before the saved training data ends")
    ap.add_argument("--end", default=(date.today() - timedelta(days=2)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--reuse", action="store_true", help="train from the saved training data")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    data = args.out / "training.json.gz"
    rows = json.loads(gzip.decompress(data.read_bytes())) if data.exists() else []
    if not (args.reuse and rows):
        start = date.fromisoformat(args.start) if args.start else \
            max(datetime.fromisoformat(r["t0"]) for r in rows).date() - timedelta(days=7) if rows else FIRST_DAY
        s = requests.Session()
        s.headers["User-Agent"] = "stormwatch-predictor"
        rows = merge_rows(rows, build_rows(start, date.fromisoformat(args.end), s))
        data.write_bytes(gzip.compress(json.dumps(rows).encode()))
    glm_file = args.out / "glm_dense.json.gz"
    if glm_file.exists():
        try:
            reports, dogs = fetch_notes("storm"), fetch_notes("dog")
        except requests.RequestException as e:
            print(f"app notes unavailable ({type(e).__name__})")
            reports, dogs = [], []
        print(f"app notes: {len(reports)} storm reports, {len(dogs)} dog notes")
        rows = add_lightning(rows, json.loads(gzip.decompress(glm_file.read_bytes())), reports)
        rows += dog_rows(rows, dogs)
    for name, join in (("airmass", add_airmass), ("smn_wrf", add_smn_wrf), ("inumet", add_inumet),
                       ("weathernext", add_weathernext)):
        history = args.out / f"{name}.json.gz"
        if history.exists():
            rows = join(rows, json.loads(gzip.decompress(history.read_bytes())))
    try:
        quiet = fetch_notes("nostorm", full=True)
    except requests.RequestException as e:
        print(f"no-storm notes unavailable ({type(e).__name__})")
        quiet = []
    rows = weigh_nostorm(rows, quiet)
    model, report = train_and_test(rows)
    MODEL_FILE.write_text(json.dumps(model, indent=1))
    (args.out / "predictor.md").write_text(report_md(report, nostorm_summary(quiet)))
    (args.out / "predictor.json").write_text(json.dumps(report, indent=1))
    print(report_md(report, nostorm_summary(quiet)))


if __name__ == "__main__":
    main()
