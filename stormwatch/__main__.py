"""Run once: python -m stormwatch [--out status.json --state state.json --notify]"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .airmass import fetch_airmass
from .alerts import decide, heads_up_due, message, wording
from .assess import assess, threshold_for
from .care import send_care_reminders
from .config import Config
from .forecast import fetch_forecast
from .headline import heads_up, headline
from .ingredients import fetch_ingredients
from .inumet import fetch_inumet
from .predictor import live_chances
from .upstream import fetch_upstream
from .satellite import fetch_satellite
from .smn import fetch_smn
from .smn_wrf import fetch_smn_wrf, live_features
from .metoffice import fetch_metoffice
from .tomorrowio import fetch_tomorrow, max_within
from .weathernext import fetch_weathernext
from .weather import calm_spells, fetch_weather, storm_hours, use_observed
from .lightning import fetch_lightning
from .notify import send_whatsapp
from .push import push_public_key, send_push
from .season import fetch_season


def short_error(e):
    """A short, public-safe error: no URLs, which can carry the home location."""
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return f"HTTP {e.response.status_code}" + (" (rate limited)" if e.response.status_code == 429 else "")
    if isinstance(e, requests.RequestException):
        return type(e).__name__
    return re.sub(r"https?://\S+", "<url>", str(e))[:200]


def safe(name, fn, errors):
    try:
        return fn()
    except Exception as e:  # one failing layer must not hide the others
        errors.append(f"{name}: {short_error(e)}")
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
            "strikes": lightning.get("strikes", []), "strike_count": lightning.get("strike_count", 0),
            "nearest_strike": lightning.get("nearest_strike"), "growth": lightning.get("growth"),
            "path": lightning.get("path"),
            "storms": [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()}
                       for s in lightning["storms"][:20]],
        },
    }


def send_test_alert():
    errors = []
    wa = safe("whatsapp", lambda: send_whatsapp(
        "*Stormwatch test*\nWhatsApp alerts are working. You'll get a message when a storm is on its way."), errors)
    phones = safe("push", lambda: send_push(
        "Stormwatch test", "Phone alerts are working. You'll get one when a storm is on its way.",
        fetch_signups=lambda secret: [],    # tests go to your own phones only, never to sign-ups
        spanish=("Prueba de Stormwatch", "Las alertas funcionan. Vas a recibir una cuando venga una tormenta.")),
        errors)
    print("WhatsApp test sent." if wa else "WhatsApp test NOT sent: add CALLMEBOT_PHONE and CALLMEBOT_APIKEY secrets.")
    print(f"Phone test sent to {phones} phone(s)." if phones else
          "Phone test NOT sent: add PUSH_SECRET and PUSH_SUBSCRIPTIONS secrets.")
    for e in errors:
        print("! " + e, file=sys.stderr)
    return 0 if (wa or phones) and not errors else 1


STALE_OK = {"weather": 3, "season": 72, "smn": 1, "satellite": 1, "metoffice": 6}     # hours an older copy may stand in


def safe_assess(sources, cfg, errors):
    """The outlook in English and Spanish. If one source's data makes the assessment fail, leave that source out
    and say so, rather than publishing nothing and sending no alert."""
    def both(src):
        kw = {k: v for k, v in src.items() if k not in ("season", "forecast", "lightning")}
        args = (src["season"], src["forecast"], src["lightning"], cfg)
        return assess(*args, **kw), assess(*args, **kw, lang="es")
    try:
        return both(sources)
    except Exception as e:
        first = short_error(e)
    for name in list(sources):
        if sources[name] is None:
            continue
        try:
            out = both({**sources, name: None})
        except Exception:
            continue
        errors.append(f"{name}: left out of the outlook ({first})")
        return out
    raise RuntimeError("outlook failed: " + first)


def previous_status(path):
    try:
        return json.loads(path.read_text()) if path else {}
    except (OSError, ValueError):
        return {}


def previous_block(path, key):
    return previous_status(path).get(key)


def fill_from_previous(status, path, now):
    """When a slow source times out, show its last good data (if recent) instead of an empty card.
    Lightning and alerts are never filled in: they must be live."""
    try:
        prev = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    for key, hours in STALE_OK.items():
        old = prev.get(key)
        if status.get(key) or not old:
            continue
        since = datetime.fromisoformat(old.get("from") or prev["generated_at"])
        if now - since > timedelta(hours=hours):
            continue
        status[key] = {**old, "from": since.isoformat()}
        if key == "weather":
            status[key]["hours"] = [h for h in old.get("hours", [])
                                    if datetime.fromisoformat(h["t"]) + timedelta(hours=1) > now]


def predictor_jump(status, previous, least=0.1):
    """When the predictor's next-12-hours chance moved a lot since the last check: which inputs changed, [before, now]."""
    now, was = (((s or {}).get("predictor") or {}).get("next12") or {} for s in (status, previous))
    if now.get("chance") is None or was.get("chance") is None or abs(now["chance"] - was["chance"]) < least:
        return None
    a, b = (((s.get("predictor_inputs") or {}).get("next12") or {}) for s in (previous, status))
    return {n: [a[n], b[n]] for n in b if n in a and abs(a[n] - b[n]) >= 0.01} or None


def append_log(path, status, now, keep_days=120, previous=None):
    """One row per run, to compare sources later."""
    storms = (status.get("lightning") or {}).get("storms") or []
    etas = [s["eta_hours"] for s in storms if s.get("eta_hours") is not None]
    windows = (status.get("forecast") or {}).get("windows") or []
    row = {"t": now.isoformat(timespec="minutes"), "level": status["level"],
           "ensemble_max_12h": max((w["probability"] for w in windows[:4]), default=None),
           "nearest_storm_km": min((s["nearest_km"] for s in storms), default=None),
           "eta_h": min(etas, default=None),
           "upstream_thunder": [x["station"] for x in ((status.get("upstream") or {}).get("stations") or [])
                                if x.get("thunder_minutes_ago") is not None],
           "satellite_growing": len((status.get("satellite") or {}).get("storms") or []),
           "smn_alerts": len((status.get("smn") or {}).get("alerts") or []),
           "metoffice_max_12h": max((w["chance"] for w in ((status.get("metoffice") or {}).get("windows") or [])[:4]),
                                    default=None),
           "tomorrow_max_12h": max_within(status.get("tomorrow"), now),
           "own_12h": ((status.get("predictor") or {}).get("next12") or {}).get("chance")}
    jump = predictor_jump(status, previous)
    if jump:
        row["own_changed"] = jump
    cutoff = (now - timedelta(days=keep_days)).isoformat()
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                if json.loads(line)["t"] >= cutoff[:16]:
                    rows.append(line)
            except (ValueError, KeyError):
                continue
    rows.append(json.dumps(row))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Storm outlook for one location.")
    ap.add_argument("--lat", type=float, default=os.environ.get("STORMWATCH_LAT") or None)
    ap.add_argument("--lon", type=float, default=os.environ.get("STORMWATCH_LON") or None)
    ap.add_argument("--out", type=Path, help="write the public outlook JSON here")
    ap.add_argument("--state", type=Path, help="alert memory between runs (read and written)")
    ap.add_argument("--notify", action="store_true", help="send WhatsApp and phone alerts when the level changes")
    ap.add_argument("--log", type=Path, help="append one comparison row per run (kept for 120 days)")
    ap.add_argument("--previous", type=Path, help="the last published outlook, to fill in a source that failed")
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
    # Work from home rounded to about 10 km. The public file lists distances to storms and airports, which
    # could otherwise pinpoint the exact home; 10 km makes no difference to storm warnings.
    cfg.lat, cfg.lon = round(cfg.lat, 1), round(cfg.lon, 1)

    errors = []
    season = safe("season", fetch_season, errors)
    forecast = safe("forecast", lambda: fetch_forecast(cfg), errors)
    lightning = safe("lightning", lambda: fetch_lightning(cfg), errors)
    if lightning and lightning.get("path_error"):
        errors.append(f"steering winds: {short_error(lightning['path_error'])}")
    prev_ing = previous_block(args.previous, "ingredients")
    ingredients = safe("ingredients", lambda: fetch_ingredients(cfg, previous=prev_ing), errors)
    upstream = safe("upstream", lambda: fetch_upstream(cfg), errors)
    satellite = safe("satellite", lambda: fetch_satellite(cfg), errors)
    smn = safe("smn", lambda: fetch_smn(cfg), errors)
    weather = safe("weather", lambda: fetch_weather(cfg), errors)
    prev_mo = previous_block(args.previous, "metoffice")
    metoffice = safe("metoffice", lambda: fetch_metoffice(cfg, previous=prev_mo), errors)
    prev_tio = previous_block(args.previous, "tomorrow")
    tomorrow = safe("tomorrow", lambda: fetch_tomorrow(cfg, previous=prev_tio), errors)
    if weather and upstream:
        home = next((x for x in upstream["stations"] if x["station"] == "SUMU"), None)
        weather["now"] = use_observed(weather["now"], home, datetime.now(timezone.utc))
    air = safe("airmass", lambda: fetch_airmass(cfg), errors)
    prev_wrf = previous_block(args.previous, "smn_wrf")
    smn_wrf = safe("smn_wrf", lambda: fetch_smn_wrf(cfg, previous=prev_wrf), errors)
    rain = safe("smn_wrf", lambda: live_features(smn_wrf, datetime.now(timezone.utc)), errors)
    prev_inumet = previous_block(args.previous, "inumet")
    inumet = safe("inumet", lambda: fetch_inumet(cfg, previous=prev_inumet), errors)
    prev_google = previous_block(args.previous, "weathernext")
    google = safe("weathernext", lambda: fetch_weathernext(cfg, previous=prev_google), errors) or {}
    predictor_inputs = {}
    predictor = safe("predictor", lambda: live_chances(ingredients, upstream, datetime.now(timezone.utc),
                                                       lightning=lightning, air=air, rain=rain, gauges=inumet,
                                                       google=google.get("inputs"),
                                                       inputs=predictor_inputs),
                     errors)
    if weather:
        now0 = datetime.now(timezone.utc)
        weather["calm"] = safe("calm", lambda: calm_spells(
            weather["hours"], storm_hours(forecast, ingredients, lightning, threshold_for(season, cfg), now0, cfg.timezone,
                                          predictor),
            cfg, now0), errors)
    sources = dict(season=season, forecast=forecast, lightning=lightning, ingredients=ingredients, upstream=upstream,
                   satellite=satellite, smn=smn, weather=weather, metoffice=metoffice, predictor=predictor)
    result, result_es = safe_assess(sources, cfg, errors)
    now = datetime.now(timezone.utc)
    status = build_status(cfg, season, forecast, lightning, result, errors, now)
    status["lines_es"] = result_es["lines"]
    status["predictor"] = predictor
    status["predictor_inputs"] = predictor_inputs
    status["satellite"] = satellite
    status["smn"] = smn
    status["metoffice"] = metoffice
    status["tomorrow"] = tomorrow
    status["airmass"] = air
    status["smn_wrf"] = smn_wrf
    status["inumet"] = inumet
    status["weathernext"] = google.get("block")      # sealed: Google's terms don't allow publishing its forecasts
    status["upstream"] = None if not upstream else {"as_of": upstream["as_of"].isoformat(),
                                                    "stations": upstream["stations"]}
    status["ingredients"] = None if not ingredients else {
        "models": ingredients["models"],
        "windows": [{"start": w["start"].isoformat(), "models": w["models"]} for w in ingredients["windows"]],
        "extras": ingredients.get("extras")}

    status["weather"] = None if not weather else {
        "now": weather["now"], "calm": weather["calm"],
        "hours": [h for h in weather["hours"] if h["t"] + timedelta(hours=1) > now]}
    if args.previous:
        fill_from_previous(status, args.previous, now)

    if args.log:
        append_log(args.log, status, now, previous=previous_status(args.previous))

    if args.state:
        state = json.loads(args.state.read_text()) if args.state.exists() else {}
        title, state = decide(result["level"], now, state)
        if title:
            # If the short wording fails, the general title and the whole outlook still go out.
            head, head_es = safe("alert wording", lambda: [headline(result["level"], sources, cfg, lang)
                                                           for lang in ("en", "es")], errors) or (None, None)
            title, lines = wording(title, result, head)
            title_es, lines_es = wording(title, result_es, head_es, "es")
            text = message(title, lines)
            sent, phones = False, 0
            if args.notify:
                sent = bool(safe("whatsapp", lambda: send_whatsapp(text), errors))
                phones = safe("push", lambda: send_push(
                    title, "\n".join(lines), spanish=(title_es, "\n".join(lines_es))), errors) or 0
                sent = sent or bool(phones)
                print(f"[alert '{title}' pushed to {phones} phone(s)]")
            if not args.notify:
                print("[alert, --notify is off]\n" + text)
            state["last_alert"] = {"at": now.isoformat(), "title": title, "sent": bool(sent), "phones": phones}
        args.state.parent.mkdir(parents=True, exist_ok=True)
        args.state.write_text(json.dumps(state, indent=1))

        chance = ((predictor or {}).get("tomorrow") or {}).get("chance")
        if heads_up_due(result["level"], chance, now, state, cfg):
            texts = safe("heads-up wording", lambda: [heads_up(chance, sources, cfg, lang, now) for lang in ("en", "es")],
                         errors)
            if texts:
                (title, lines), (title_es, lines_es) = texts
                state["tomorrow_alert_at"] = now.isoformat()
                if args.notify:
                    safe("whatsapp", lambda: send_whatsapp(message(title, lines)), errors)
                    phones = safe("push", lambda: send_push(
                        title, "\n".join(lines), spanish=(title_es, "\n".join(lines_es))), errors) or 0
                    print(f"[alert '{title}' pushed to {phones} phone(s)]")
                else:
                    print("[alert, --notify is off]\n" + message(title, lines))
                args.state.write_text(json.dumps(state, indent=1))

    if args.notify:         # after the storm alert, which matters more
        safe("pet care reminders", send_care_reminders, errors)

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
