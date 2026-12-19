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


def send_test_alert():
    errors = []
    wa = safe("whatsapp", lambda: send_whatsapp(
        "*Stormwatch test*\nWhatsApp alerts are working. You'll get a message when a storm is on its way."), errors)
    phones = safe("push", lambda: send_push(
        "Stormwatch test", "Phone alerts are working. You'll get one when a storm is on its way."), errors)
    print("WhatsApp test sent." if wa else "WhatsApp test NOT sent: add CALLMEBOT_PHONE and CALLMEBOT_APIKEY secrets.")
    print(f"Phone test sent to {phones} phone(s)." if phones else
          "Phone test NOT sent: add PUSH_SECRET and PUSH_SUBSCRIPTIONS secrets.")
    for e in errors:
        print("! " + e, file=sys.stderr)
    return 0 if (wa or phones) and not errors else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Storm outlook for one location.")
    ap.add_argument("--lat", type=float, default=os.environ.get("STORMWATCH_LAT") or None)
    ap.add_argument("--lon", type=float, default=os.environ.get("STORMWATCH_LON") or None)
    ap.add_argument("--out", type=Path, help="write the public outlook JSON here")
    ap.add_argument("--state", type=Path, help="alert memory between runs (read and written)")
    ap.add_argument("--notify", action="store_true", help="send WhatsApp and phone alerts when the level changes")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--test-alert", action="store_true", help="send one test alert (WhatsApp and phone) and stop")
    args = ap.parse_args(argv)
    if args.test_alert:
        return send_test_alert()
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
