"""Combine the three layers into one alert level and a short message."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .geo import compass
from .google import summary as google_summary
from .weather import max_gust, rain_3h

LEVELS = ["clear", "watch", "warning", "imminent"]
MODEL_NAMES = {"ecmwf_ifs025": "ECMWF", "gfs_seamless": "GFS", "icon_seamless": "ICON"}
PHASE_NAMES = {
    "strong_el_nino": "strong El Nino", "moderate_el_nino": "moderate El Nino",
    "weak_el_nino": "weak El Nino", "neutral": "neutral", "la_nina": "La Nina",
}


def threshold_for(season, cfg):
    if not season:
        return cfg.base_threshold
    return cfg.season_thresholds.get(season["phase"], cfg.base_threshold)


def assess(season, forecast, lightning, cfg, now_local=None, ingredients=None, upstream=None,
           satellite=None, smn=None, weather=None, google=None):
    level, lines = "clear", []
    raise_to = lambda new: LEVELS[max(LEVELS.index(level), LEVELS.index(new))]
    thr = threshold_for(season, cfg)

    if season:
        elevated = season["phase"].endswith("el_nino") and season["phase"] != "weak_el_nino"
        lines.append(f"Season: {PHASE_NAMES[season['phase']]} (index {season['index']:+.2f}, {season['period']}). "
                     f"Storm season risk {'elevated' if elevated else 'normal'}; warning at {thr:.0%} of runs.")
    else:
        lines.append("Season: El Nino data unavailable; using the normal threshold.")

    if forecast:
        windows = forecast["windows"]
        top = max(windows, key=lambda w: w["probability"], default=None)
        first_hit = next((w for w in windows if w["probability"] >= thr), None)
        if first_hit:
            hours_ahead = (first_hit["start"] - windows[0]["start"]).total_seconds() / 3600
            level = raise_to("warning" if hours_ahead <= 12 else "watch")
            lines.append(f"Next 48 h: {first_hit['probability']:.0%} of {forecast['runs']} runs show storms "
                         f"{first_hit['start']:%a %H:%M} to {first_hit['end']:%H:%M}.")
        elif top:
            lines.append(f"Next 48 h: no window reaches {thr:.0%}. Highest is {top['probability']:.0%} "
                         f"({top['start']:%a %H:%M}).")
    else:
        lines.append("Next 48 h: forecast data unavailable.")

    if ingredients:
        hits = [w for w in ingredients["windows"] if w["models"]]
        if hits:
            first = hits[0]
            hours_ahead = (first["start"] - datetime.now(timezone.utc)).total_seconds() / 3600
            level = raise_to("warning" if hours_ahead < 12 else "watch")
            local = first["start"].astimezone(ZoneInfo(cfg.timezone))
            lines.append(f"Storm ingredients: {', '.join(MODEL_NAMES.get(m, m) for m in first['models'])} "
                         f"{'signals' if len(first['models']) == 1 else 'signal'} a storm from {local:%a %H:%M}.")
        else:
            lines.append("Storm ingredients: no model signals a storm in the next 48 h.")

    if lightning:
        storms = lightning["storms"]
        if not storms:
            lines.append(f"Storms on their way: no lightning within {cfg.watch_radius_km:.0f} km.")
        for s in storms[:3]:
            where = f"{s['nearest_km']:.0f} km {compass(s['direction'])}"
            if s["nearest_km"] <= cfg.overhead_km:
                level = raise_to("imminent")
                lines.append(f"Lightning overhead or very close ({where}, {s['flashes']} flashes in "
                             f"{cfg.recent_minutes} min).")
            elif s["eta_hours"] is not None:
                eta = s["eta_hours"]
                level = raise_to("imminent" if eta <= 1 else "warning" if eta <= 8 else level)
                lines.append(f"Storm {where}, approaching at about {s['closing_kmh']:.0f} km/h, "
                             f"arrival in about {eta:.1f} h.")
            else:
                moving = "moving away or sideways" if s["speed_kmh"] is not None else "motion unknown yet"
                lines.append(f"Storm {where}, {moving}.")
    else:
        lines.append("Storms on their way: lightning data unavailable.")

    if upstream:
        stations = upstream["stations"]
        stormy = [x for x in stations if x["thunder_minutes_ago"] is not None
                  and x["distance_km"] <= cfg.upstream_max_km and x["station"] != "SUMU"]
        home = next((x for x in stations if x["station"] == "SUMU"), None)
        likely = [x for x in stormy if cfg.upstream_odds.get(x["station"], 0) >= cfg.upstream_min_odds]
        if likely:
            level = raise_to("watch")
            x = max(likely, key=lambda x: cfg.upstream_odds[x["station"]])
            odds = cfg.upstream_odds[x["station"]]
            lines.append(f"Upstream: thunder at {x['name']} ({x['distance_km']} km {x['direction']}) "
                         f"{x['thunder_minutes_ago']} min ago. In past years, {odds:.0%} of storms there "
                         f"reached Montevideo within 12 h.")
        others = [x for x in stormy if x not in likely]
        if others:
            lines.append("Thunder also at " + ", ".join(f"{x['name']} ({x['distance_km']} km {x['direction']})"
                                                       for x in others[:3]) + ", which rarely reaches Montevideo.")
        if home and ((home["pressure_1h"] is not None and home["pressure_1h"] <= cfg.pressure_drop_1h)
                     or (home["pressure_3h"] is not None and home["pressure_3h"] <= cfg.pressure_drop_3h)):
            level = raise_to("watch")
            lines.append(f"Pressure at Carrasco is falling fast ({home['pressure_1h']} hPa in 1 h, "
                         f"{home['pressure_3h']} hPa in 3 h).")
        gusty = [x for x in stations if x["max_gust_kt"] and x["max_gust_kt"] >= cfg.gust_kt
                 and x["distance_km"] <= cfg.upstream_max_km]
        if gusty:
            g = max(gusty, key=lambda x: x["max_gust_kt"])
            lines.append(f"Strong gusts at {g['name']}: {g['max_gust_kt'] * 1.852:.0f} km/h.")
        if not stormy and not gusty:
            lines.append("Upstream airports: no thunder or strong gusts reported.")

    if satellite:
        near = [x for x in satellite["storms"] if x["distance_km"] <= cfg.satellite_near_km]
        if near:
            first = near[0]
            level = raise_to("watch")
            lines.append(f"Satellite: storm clouds building {first['distance_km']} km {first['direction']} "
                         f"(tops {first['coldest_c']} C, {len(near)} area{'s' if len(near) > 1 else ''} "
                         f"within {cfg.satellite_near_km:.0f} km). Experimental.")
        else:
            lines.append(f"Satellite: no fast-growing storm clouds within {cfg.satellite_near_km:.0f} km.")

    if smn:
        if smn["alerts"]:
            a = smn["alerts"][0]
            level = raise_to("watch")
            where = a["area"].title() or f"an area {a['distance_km']} km away"
            lines.append(f"Argentina SMN: {a['level']} alert for {a['phenomenon'].lower()} in {where}"
                         f"{' and more' if len(smn['alerts']) > 1 else ''}.")
        else:
            lines.append("Argentina SMN: no storm alerts near the Río de la Plata.")

    if weather:
        tz = ZoneInfo(cfg.timezone)
        now = datetime.now(timezone.utc)
        gust, at = max_gust(weather["hours"], now, cfg.wind_within_h)
        if gust is not None and gust >= cfg.wind_gust_kmh:
            level = raise_to("watch")
            lines.append(f"Wind: gusts up to {gust} km/h around {at.astimezone(tz):%a %H:%M}.")
        elif gust is not None:
            lines.append(f"Wind: gusts up to {gust} km/h in the next {cfg.wind_within_h} h.")
        mm, at = rain_3h(weather["hours"], now, cfg.heavy_rain_within_h)
        if mm >= cfg.heavy_rain_3h_mm:
            level = raise_to("watch")
            lines.append(f"Heavy rain: about {mm:.0f} mm in 3 h from {at.astimezone(tz):%a %H:%M}.")
        calm = weather.get("calm")
        if calm:
            lines.append(calm_line(calm, tz))

    if google:   # comparison only: shown and logged, never changes the level
        pct, at = google_summary(google, datetime.now(timezone.utc))
        if pct is not None:
            lines.append(f"Google (comparison only): thunderstorm chance up to {pct}%"
                         + (f" around {at.astimezone(ZoneInfo(cfg.timezone)):%a %H:%M}." if pct else " in the next 12 h."))

    return {"level": level, "lines": lines}


def calm_line(calm, tz):
    fmt = lambda t: t.astimezone(tz).strftime("%a %H:%M")
    if calm["now"]:
        return "Calm for the next 48 h." if calm["open_ended"] else f"Calm now, until about {fmt(calm['until'])}."
    if calm["next_start"]:
        end = "" if calm["open_ended"] else f" to {fmt(calm['next_end'])}"
        return f"Not calm now. Next calm spell: {fmt(calm['next_start'])}{end}."
    return "No calm spell of 3 h or more in the next 48 h."
