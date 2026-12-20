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


def features(horizon, t0, model_windows, thunder_hours=None, pressure_3h=None):
    """model_windows: {model: {window_start: window}}. thunder_hours: {station: set of hours with thunder}."""
    lo, hi = HORIZONS[horizon]
    starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
    f = {}
    for m in HORIZON_MODELS[horizon]:
        mw = model_windows.get(m) or {}
        f.update(model_features(m, [mw.get(s) for s in starts], extras=horizon == "next12" and m in EXTRA_SHORT))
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


def probability(model, f):
    """Chance of a storm from a trained model: "logistic" (weights) or "trees" (boosted decision trees,
    each node [feature, threshold, left, right, leaf value or None])."""
    x = [f.get(n, 0.0) for n in model["names"]]
    if model.get("kind") == "trees":
        z = model["base"]
        for tree in model["trees"]:
            i = 0
            while tree[i][4] is None:
                feat, thr, left, right, _ = tree[i]
                i = left if x[feat] <= thr else right
            z += tree[i][4]
    else:
        z = float(((np.array(x) - np.array(model["mean"])) / np.array(model["std"])) @ np.array(model["weights"])
                  + model["bias"])
    return float(1 / (1 + math.exp(-z)))


def load_model(path=MODEL_FILE):
    return json.loads(path.read_text()) if path.exists() else None


def live_chances(ingredients, upstream, now, model=None, lightning=None):
    """The predictor's chances from the live check's own data, or None before it has been trained."""
    model = model or load_model()
    if not model or not ingredients:
        return None
    stations = (upstream or {}).get("stations") or []
    thunder = {x["station"]: {now - timedelta(minutes=x["thunder_minutes_ago"])}
               for x in stations if x.get("thunder_minutes_ago") is not None}
    home = next((x for x in stations if x["station"] == "SUMU"), {})
    out = {}
    for horizon, m in model["horizons"].items():
        f = features("next12" if horizon == "dog" else horizon, now, ingredients["raw"], thunder, home.get("pressure_3h"))
        f["rules"] = 1.0 if rules_flag("next12" if horizon == "dog" else horizon, now, ingredients["raw"], thunder, home.get("pressure_3h"), _cfg()) else 0.0
        if horizon in ("next12", "dog") and "lightning_near" in m["names"]:
            if not lightning or not lightning.get("glm_recent"):
                continue                         # without lightning data this question can't be answered fairly
            f.update(lightning_features(lightning["glm_recent"], lightning.get("glm_earlier")))
        p = probability(m, f)
        out[horizon] = {"chance": round(p, 3), "alert_at": m["alert_cut"]}
    return {"trained": model["trained"], **out}


# ---------- training ----------

def fit_logistic(X, y, l2=1.0, steps=3000, lr=0.5):
    mean, std = X.mean(0), X.std(0)
    std[std == 0] = 1
    Z = (X - mean) / std
    w, b = np.zeros(X.shape[1]), math.log(y.mean() / (1 - y.mean()))
    for _ in range(steps):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        w -= lr * (Z.T @ (p - y) / len(y) + l2 * w / len(y))
        b -= lr * float((p - y).mean())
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


def build_rows(start, end, session):
    storms, reported = fetch_truth(start, end, session)
    print(f"truth: {len(storms)} thunder windows", flush=True)
    thunder, pressure = fetch_observations(start, end, session)
    model_windows = {}
    for lead in ("short", "day1"):
        names = MODELS if lead == "short" else MODELS + DAY1_MODELS
        model_windows[lead] = {}
        for m in names:
            model_windows[lead][m] = windows_from_hourly(fetch_model(m, lead, start, end, session, extra=True))
            print(f"{lead} {m}: {len(model_windows[lead][m])} windows", flush=True)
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
            rows.append({"horizon": horizon, "t0": t0.isoformat(), "storm": int(any(s in storms for s in starts)),
                         "rules": int(rules_flag(horizon, t0, mw, thunder, p3, _cfg())),
                         **features(horizon, t0, mw, thunder, p3)})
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


def fetch_notes(kind):
    """Times of the app's anonymous notes ("dog" or "storm"), if this job may read them."""
    import os
    from .push import list_token
    url, secret = os.environ.get("SIGNUP_URL"), os.environ.get("PUSH_SECRET")
    if not url or not secret:
        return []
    r = requests.get(url.rstrip("/") + "/" + kind, headers={"Authorization": "Bearer " + list_token(secret)},
                     timeout=60)
    r.raise_for_status()
    return [datetime.fromisoformat(n["t"].replace("Z", "+00:00")) for n in r.json()]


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


def fit_trees(X, y):
    """Boosted decision trees (scikit-learn, only needed for training), exported as plain lists."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    clf = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_depth=3, min_samples_leaf=40,
                                         l2_regularization=1.0, early_stopping=False, random_state=0).fit(X, y)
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


def train_and_test(rows, learners=("logistic", "trees")):
    model, report = {"trained": date.today().isoformat(), "horizons": {}}, {}
    for horizon in sorted({r["horizon"] for r in rows}, key=["next12", "tomorrow", "dog"].index):
        hr = [r for r in rows if r["horizon"] == horizon]
        names = sorted({k for r in hr for k in r} - {"horizon", "t0", "storm"})   # today's rules' answer is one input
        X = np.array([[r.get(n, 0.0) for n in names] for r in hr])
        y = np.array([r["storm"] for r in hr], dtype=float)
        rules = np.array([r["rules"] for r in hr], dtype=bool)
        test = np.array([datetime.fromisoformat(r["t0"]) >= TEST_FROM for r in hr])
        if horizon == "dog":                     # too new for a test year: hold out its last third instead
            test = np.arange(len(hr)) >= len(hr) * 2 // 3
        if y[~test].sum() < 5 or y[test].sum() < 2:
            print(f"{horizon}: not enough cases yet ({int(y.sum())} positive)")
            continue
        fits = {"logistic": lambda A, b: {"kind": "logistic", **fit_logistic(A, b)}, "trees": fit_trees}
        tried = {}
        for kind in learners:
            m = {"names": names, **fits[kind](X[~test], y[~test])}
            tried[kind] = (m, np.array([probability(m, dict(zip(names, row))) for row in X[test]]))
        kind = max(tried, key=lambda k: scores(tried[k][1], y[test])["brier_skill"])
        m, p = tried[kind]
        yt, rt = y[test], rules[test]
        # Cut-off with the same hit rate as today's rules, and the one with the best CSI.
        rule_score = scores(rt.astype(float), yt, rt)
        cuts = np.linspace(0.02, 0.9, 89)
        same = min(cuts, key=lambda c: abs(scores(p, yt, p >= c)["hit_rate"] - rule_score["hit_rate"]))
        best = max(cuts, key=lambda c: scores(p, yt, p >= c)["csi"])
        report[horizon] = {
            "train_cases": int((~test).sum()), "test_cases": int(test.sum()), "test_storm_share": float(yt.mean()),
            "rules": rule_score, "predictor": scores(p, yt),
            "same_hit_rate": {"cut": float(same), **scores(p, yt, p >= same)},
            "best": {"cut": float(best), **scores(p, yt, p >= best)},
            "learner": kind, "learners": {k: scores(v[1], yt)["brier_skill"] for k, v in tried.items()},
            "weights": importance(m, X[test], yt, names)[:8]}
        # The live model learns from every year, using the learner and cut-off picked on the test year.
        model["horizons"][horizon] = {"names": names, **fits[kind](X, y), "alert_cut": round(float(best), 2)}
    return model, report


def report_md(report):
    lines = [f"# Stormwatch's own predictor: tested on the year from {TEST_FROM:%Y-%m-%d}, trained on the years before", "",
             "Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.",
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
                  "", f"Brier skill of the percentage: {r['predictor']['brier_skill']:.2f} "
                      f"(learner: {r['learner']}; " + ", ".join(f"{k} {v:.2f}" for k, v in r["learners"].items()) + ")",
                  "", "Signals that matter most: " + ", ".join(f"{n} ({w:+.3f})" for n, w in r["weights"][:6]), ""]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=(date.today() - timedelta(days=2)).isoformat())
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--reuse", action="store_true", help="train from the saved training data")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    data = args.out / "training.json.gz"
    if args.reuse and data.exists():
        rows = json.loads(gzip.decompress(data.read_bytes()))
    else:
        s = requests.Session()
        s.headers["User-Agent"] = "stormwatch-predictor"
        rows = build_rows(date.fromisoformat(args.start), date.fromisoformat(args.end), s)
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
    model, report = train_and_test(rows)
    MODEL_FILE.write_text(json.dumps(model, indent=1))
    (args.out / "predictor.md").write_text(report_md(report))
    (args.out / "predictor.json").write_text(json.dumps(report, indent=1))
    print(report_md(report))


if __name__ == "__main__":
    main()
