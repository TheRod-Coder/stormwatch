"""Combine the three layers into one alert level and a short message."""
from .geo import compass

LEVELS = ["clear", "watch", "warning", "imminent"]
PHASE_NAMES = {
    "strong_el_nino": "strong El Nino", "moderate_el_nino": "moderate El Nino",
    "weak_el_nino": "weak El Nino", "neutral": "neutral", "la_nina": "La Nina",
}


def threshold_for(season, cfg):
    if not season:
        return cfg.base_threshold
    return cfg.season_thresholds.get(season["phase"], cfg.base_threshold)


def assess(season, forecast, lightning, cfg, now_local=None, tutiempo=None):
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

    if tutiempo:
        # Shadow source: shown and logged, but it doesn't change the level until it proves itself.
        if tutiempo["storm_hours"]:
            first = tutiempo["storm_hours"][0]
            lines.append(f"Tutiempo: thunderstorms forecast from {first['date']} {first['hour']}.")
        elif tutiempo["storm_days"]:
            lines.append(f"Tutiempo: thunderstorms possible on {', '.join(d['date'] for d in tutiempo['storm_days'][:3])}.")
        else:
            lines.append("Tutiempo: no thunderstorms in its 7-day forecast.")

    return {"level": level, "lines": lines}
