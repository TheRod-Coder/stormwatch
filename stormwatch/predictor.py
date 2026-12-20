"""Stormwatch's own storm predictor: one honest percentage, learned from past storms at Carrasco.

It combines the signals the fixed rules look at one by one: what each forecast model says (storm energy,
instability, rain, its own thunder forecast), thunder at upstream airports, Carrasco's pressure trend
and the time of year. A logistic regression weighs them, trained on 2023-2025 and tested on 2026,
so the test years were never seen while learning.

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

from .replay import DAY1_MODELS, MODELS, WINDOW_H, fetch_model, fetch_truth, window_of, windows_from_hourly

MODEL_FILE = Path(__file__).with_name("predictor_model.json")
# Airports whose thunder reaches Montevideo about half the time (see results/replay.md), and the rest.
NEAR_UPSTREAM = ["SAEZ", "SABE", "SADF", "SUCA", "SAAG"]
FAR_UPSTREAM = ["SAZM", "SAAR", "SULS", "SUDU", "SAAV", "SAAP", "SUSO", "SAAC", "SBPK"]
UPSTREAM_HOURS = 2            # same as the live check: thunder in the last 2 h counts
HORIZONS = {"next12": (0, 12), "tomorrow": (12, 36)}
LEAD = {"next12": "short", "tomorrow": "day1"}
HORIZON_MODELS = {"next12": MODELS, "tomorrow": MODELS + DAY1_MODELS}
TEST_FROM = datetime(2026, 1, 1, tzinfo=timezone.utc)


# ---------- features (shared by training and the live check) ----------

def model_features(model, windows):
    """Squash one model's 3-hour windows over the horizon into four numbers between about 0 and 1."""
    cape = max((w["cape"] for w in windows if w and w["cape"] is not None), default=None)
    li = min((w["lifted_index"] for w in windows if w and w["lifted_index"] is not None), default=None)
    rain = sum(w["precipitation"] for w in windows if w)
    code = any(w and w["weather_code"] is not None and w["weather_code"] >= 95 for w in windows)
    return {f"{model}_cape": math.log1p(cape) / 8 if cape else 0.0,
            f"{model}_instability": min(max(-li, 0), 10) / 10 if li is not None else 0.0,
            f"{model}_rain": math.log1p(rain) / 3,
            f"{model}_thunder": 1.0 if code else 0.0}


def lightning_features(per_file):
    """per_file: satellite flashes per 20-second file, {"near": under 100 km, "mid": 100 to 400 km}."""
    return {"lightning_near": math.log1p(per_file["near"]) / 4, "lightning_mid": math.log1p(per_file["mid"]) / 5}


def features(horizon, t0, model_windows, thunder_hours=None, pressure_3h=None):
    """model_windows: {model: {window_start: window}}. thunder_hours: {station: set of hours with thunder}."""
    lo, hi = HORIZONS[horizon]
    starts = [window_of(t0 + timedelta(hours=h)) for h in range(lo, hi, WINDOW_H)]
    f = {}
    for m in HORIZON_MODELS[horizon]:
        mw = model_windows.get(m) or {}
        f.update(model_features(m, [mw.get(s) for s in starts]))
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
    """Chance of a storm, from a trained model ({"names", "mean", "std", "weights", "bias"})."""
    x = np.array([f.get(n, 0.0) for n in model["names"]])
    z = ((x - np.array(model["mean"])) / np.array(model["std"])) @ np.array(model["weights"]) + model["bias"]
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
        f = features(horizon, now, ingredients["raw"], thunder, home.get("pressure_3h"))
        f["rules"] = 1.0 if rules_flag(horizon, now, ingredients["raw"], thunder, home.get("pressure_3h"), _cfg()) else 0.0
        if horizon == "next12" and "lightning_near" in m["names"]:
            if not lightning or "per_file" not in lightning:
                continue                         # without lightning data this question can't be answered fairly
            f.update(lightning_features(lightning["per_file"]))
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
            model_windows[lead][m] = windows_from_hourly(fetch_model(m, lead, start, end, session))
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


def add_lightning(rows, glm):
    """Join the satellite lightning history (glm_history.py) onto the next-12-hours rows that have it."""
    kept = []
    for r in rows:
        if r["horizon"] == "next12":
            counts = glm.get(r["t0"])
            if counts is None:
                continue
            r = {**r, **lightning_features({"near": counts[0], "mid": counts[1]})}
        kept.append(r)
    return kept


def train_and_test(rows):
    model, report = {"trained": date.today().isoformat(), "horizons": {}}, {}
    for horizon in HORIZONS:
        hr = [r for r in rows if r["horizon"] == horizon]
        names = [k for k in hr[0] if k not in ("horizon", "t0", "storm")]   # today's rules' answer is one input
        X = np.array([[r[n] for n in names] for r in hr])
        y = np.array([r["storm"] for r in hr], dtype=float)
        rules = np.array([r["rules"] for r in hr], dtype=bool)
        test = np.array([datetime.fromisoformat(r["t0"]) >= TEST_FROM for r in hr])
        fit = fit_logistic(X[~test], y[~test])
        m = {"names": names, **fit}
        p = np.array([probability(m, dict(zip(names, row))) for row in X[test]])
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
            "weights": sorted(zip(names, fit["weights"]), key=lambda x: -abs(x[1]))}
        # The live model learns from every year, using the cut-off picked on the test year.
        model["horizons"][horizon] = {"names": names, **fit_logistic(X, y), "alert_cut": round(float(best), 2)}
    return model, report


def report_md(report):
    lines = ["# Stormwatch's own predictor: tested on 2026, trained on 2023-2025", "",
             "Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.",
             "Brier skill: 0 = no better than always saying the average, 1 = perfect.", ""]
    for horizon, r in report.items():
        title = "Next 12 hours" if horizon == "next12" else "Tomorrow (12 to 36 hours ahead)"
        s, b, rl = r["same_hit_rate"], r["best"], r["rules"]
        lines += [f"## {title}", "",
                  f"{r['test_cases']} test cases ({r['test_storm_share']:.0%} with a storm); trained on {r['train_cases']}.", "",
                  "| | Hit rate | False alarms | CSI |", "| --- | --- | --- | --- |",
                  f"| Today's rules | {rl['hit_rate']:.0%} | {rl['false_alarms']:.0%} | {rl['csi']:.2f} |",
                  f"| Predictor, same hit rate (alert at {s['cut']:.0%}) | {s['hit_rate']:.0%} | {s['false_alarms']:.0%} | {s['csi']:.2f} |",
                  f"| Predictor, best balance (alert at {b['cut']:.0%}) | {b['hit_rate']:.0%} | {b['false_alarms']:.0%} | {b['csi']:.2f} |",
                  "", f"Brier skill of the percentage: {r['predictor']['brier_skill']:.2f}", "",
                  "Strongest signals: " + ", ".join(f"{n} ({w:+.2f})" for n, w in r["weights"][:6]), ""]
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
    glm_file = args.out / "glm_history.json.gz"
    if glm_file.exists():
        rows = add_lightning(rows, json.loads(gzip.decompress(glm_file.read_bytes())))
    model, report = train_and_test(rows)
    MODEL_FILE.write_text(json.dumps(model, indent=1))
    (args.out / "predictor.md").write_text(report_md(report))
    (args.out / "predictor.json").write_text(json.dumps(report, indent=1))
    print(report_md(report))


if __name__ == "__main__":
    main()
