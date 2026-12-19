"""Run once: python -m stormwatch [--out status.json --state state.json --notify]"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .alerts import decide, message
from .assess import assess, threshold_for
from .config import Config
from .forecast import fetch_forecast
from .lightning import fetch_lightning
from .notify import send_whatsapp
from .push import push_public_key, send_push
from .season import fetch_season


def safe(name, fn, errors):
    try:
        return fn()
    except Exception as e:  # one failing layer must not hide the others
        errors.append(f"{name}: {e}")
        return None


def build_status(cfg, season, forecast, lightning, result, errors, now):
    """The public outlook the web page reads. Home is rounded to about 10 km on purpose."""
    return {
        "generated_at": now.isoformat(),
        "level": result["level"],
        "lines": result["lines"],
        "errors": errors,
        "push_public_key": push_public_key(),
        "area": {"lat": round(cfg.lat, 1), "lon": round(cfg.lon, 1), "radius_km": cfg.watch_radius_km},
        "season": season,
        "threshold": threshold_for(season, cfg),
        "forecast": None if not forecast else {
            "models": forecast["models"], "runs": forecast["runs"],
            "windows": [{"start": w["start"].isoformat(), "end": w["end"].isoformat(),
                         "probability": round(w["probability"], 3)} for w in forecast["windows"]],
        },
        "lightning": None if not lightning else {
            "as_of": lightning["as_of"].isoformat(), "recent_flashes": lightning["recent_flashes"],
            "storms": [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()}
                       for s in lightning["storms"][:20]],
        },
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Storm outlook for one location.")
    ap.add_argument("--lat", type=float, default=os.environ.get("STORMWATCH_LAT") or None)
    ap.add_argument("--lon", type=float, default=os.environ.get("STORMWATCH_LON") or None)
    ap.add_argument("--out", type=Path, help="write the public outlook JSON here")
    ap.add_argument("--state", type=Path, help="alert memory between runs (read and written)")
    ap.add_argument("--notify", action="store_true", help="send WhatsApp and phone alerts when the level changes")
    ap.add_argument("--test-alert", action="store_true", help="send a test alert to every channel now")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cfg = Config()
    if args.lat is not None:
        cfg.lat = float(args.lat)
    if args.lon is not None:
        cfg.lon = float(args.lon)

    errors = []
    season = safe("season", fetch_season, errors)
    forecast = safe("forecast", lambda: fetch_forecast(cfg), errors)
    lightning = safe("lightning", lambda: fetch_lightning(cfg), errors)
    result = assess(season, forecast, lightning, cfg)
    now = datetime.now(timezone.utc)
    status = build_status(cfg, season, forecast, lightning, result, errors, now)

    if args.test_alert:
        lines = ["This is a test. Real alerts look like this.", f"Current level: {result['level']}."]
        safe("whatsapp", lambda: send_whatsapp(message("Stormwatch test alert", {"lines": lines})), errors)
        safe("push", lambda: send_push("Stormwatch test alert", "\n".join(lines)), errors)

    if args.state:
        state = json.loads(args.state.read_text()) if args.state.exists() else {}
        title, state = decide(result["level"], now, state)
        if title:
            text = message(title, result)
            sent = False
            if args.notify:
                sent = bool(safe("whatsapp", lambda: send_whatsapp(text), errors))
                sent = bool(safe("push", lambda: send_push(title, "\n".join(result["lines"])), errors)) or sent
            if not args.notify:
                print("[alert, --notify is off]\n" + text)
            state["last_alert"] = {"at": now.isoformat(), "title": title, "sent": bool(sent)}
        args.state.parent.mkdir(parents=True, exist_ok=True)
        args.state.write_text(json.dumps(state, indent=1))

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(status, default=str, indent=1))

    if args.json:
        print(json.dumps(status, default=str, indent=2))
    else:
        print(f"STORM LEVEL: {result['level'].upper()}")
        for line in result["lines"]:
            print("- " + line)
    for e in errors:
        print("! " + e, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
