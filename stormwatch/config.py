"""Settings. Every threshold here is a first guess, to be tuned with the replay test."""
from dataclasses import dataclass, field


@dataclass
class Config:
    # Home location. Default: central Montevideo.
    lat: float = -34.90
    lon: float = -56.16
    timezone: str = "America/Montevideo"

    # Layer 2: ensemble forecasts (Open-Meteo).
    ensemble_models: tuple = ("ecmwf_ifs025", "gfs025", "icon_seamless")
    forecast_hours: int = 48
    window_hours: int = 3               # probability is reported per 3-hour window
    storm_cape: float = 250.0           # J/kg; the replay found 250 beats 1000 (see results/replay.md)
    storm_precip: float = 2.0           # mm over the 3-hour window, guess
    base_threshold: float = 0.60        # share of runs needed to warn, normal season

    # Layer 2b: storm ingredients from three models, thresholds from the 2023-2026 replay at Carrasco.
    # Short range (under 12 h): 67% of thunder windows warned, 40% of warnings false.
    ingredients_short: dict = field(default_factory=lambda: {"kind": "combo", "cape": 250, "li": 0, "rain": 2})
    # Day ahead (12 to 48 h): 42% warned, 44% false. Weaker, so it only raises a watch.
    ingredients_day1: dict = field(default_factory=lambda: {"kind": "combo", "cape": 500, "li": 0, "rain": 1})

    # Stormwatch's own predictor raises a warning by itself from this chance of a storm in the next 12 h. Below it, a storm
    # that only the forecast models see is a watch. Replaying 167 storms (2023-2026) this warned 70% of them 6 h or more
    # ahead instead of 50%, with 46 false alerts a year instead of 42.
    own_warning_chance: float = 0.15

    # A heads-up a day before: our own chance of a storm 12 to 36 h from now. Replaying 117 storms (2024-2026, each year
    # predicted by a model trained on the others), 25% gave 90% of them a heads-up 6 h or more ahead, with about 86
    # heads-ups a year, 33 of them wrong. At 33%: 87%, 75 and 25. Rod prefers an extra alert to a missed storm.
    tomorrow_alert_chance: float = 0.25
    tomorrow_alert_hours: tuple = (7, 23)     # local time; it can wait for the morning, so it never wakes anyone
    tomorrow_alert_gap_h: int = 20            # at most about one a day

    # Upstream stations (METAR). Thresholds are first guesses until the upstream replay says otherwise.
    upstream_thunder_hours: float = 2.0       # thunder reported in the last 2 h counts
    upstream_max_km: float = 400.0
    # From the 2023-2026 replay: share of each airport's thunder episodes followed by thunder at Carrasco
    # within 12 h. Airports at or above upstream_min_odds raise a watch; the rest are only listed.
    upstream_odds: dict = field(default_factory=lambda: {
        "SAEZ": 0.51, "SABE": 0.50, "SADF": 0.49, "SUCA": 0.44, "SAAG": 0.36, "SAZM": 0.31, "SAAR": 0.27,
        "SULS": 0.26, "SUDU": 0.26, "SAAV": 0.21, "SAAP": 0.21, "SUSO": 0.17, "SAAC": 0.17, "SBPK": 0.07})
    upstream_min_odds: float = 0.35
    pressure_drop_1h: float = -2.0            # hPa in 1 h at Carrasco: a sharp drop
    pressure_drop_3h: float = -3.0            # hPa in 3 h
    gust_kt: float = 35.0                     # about 65 km/h

    # Satellite cloud tops (GOES-19 band 13). Common nowcasting rules of thumb, not yet tuned here.
    metoffice_chance: float = 0.30            # Met Office lightning chance that raises a watch (warning within 12 h)
    satellite_box_deg: float = 4.0            # degrees around home to read
    satellite_minutes_apart: int = 30
    satellite_cold_k: float = 243.0           # tops at -30 C or colder
    satellite_cooling_k: float = 8.0          # cooled at least 8 K in 30 min
    satellite_was_cloud_k: float = 273.0      # 30 min earlier it was already cloud (0 C or colder)
    satellite_min_pixels: int = 15
    satellite_cell_deg: float = 0.5
    satellite_near_km: float = 150.0

    # Everyday weather at home (Open-Meteo best match). Wind and heavy rain raise a watch on their own.
    wind_gust_kmh: float = 60.0               # forecast gusts this strong in the next 12 h
    wind_within_h: int = 12
    heavy_rain_3h_mm: float = 20.0            # rain in 3 hours, next 24 h
    heavy_rain_within_h: int = 24
    calm_rain_mm: float = 0.2                 # a calm hour: almost no rain,
    calm_rain_prob: float = 40.0              # rain unlikely,
    calm_gust_kmh: float = 40.0               # no strong gusts, no thunder, no storm layer flagging it
    calm_min_hours: int = 3
    pressure_history_hours: int = 24

    # Argentina SMN warnings (CAP feed): storm-related areas within this distance count.
    smn_max_km: float = 300.0
    smn_max_docs: int = 60

    # Layer 3: satellite lightning (GOES-19 GLM).
    watch_radius_km: float = 400.0
    recent_minutes: int = 10
    strike_minutes: int = 30            # strikes shown on the map
    max_strikes: int = 4000
    earlier_minutes: tuple = (40, 50)   # minutes ago, used to measure storm motion
    max_storm_speed_kmh: float = 110.0
    growth_rings: tuple = (60, 150)          # km: lightning growing within 60 km -> imminent, within 150 km -> warning
    growth_min_flashes: tuple = (1, 10)      # at least this many flashes in each ring in recent_minutes
    overhead_km: float = 30.0
    # With steering winds (steering.py): lightning growing within 150 km only warns if a storm's path passes this close
    # within path_hours, and a storm due within path_hours warns by itself. See results/steering.md.
    path_km: float = 100.0
    path_hours: float = 3.0
    cluster_cell_deg: float = 0.25
    min_flashes_per_cluster: int = 3

    # Season multipliers on base_threshold, by El Nino strength.
    season_thresholds: dict = field(default_factory=lambda: {
        "strong_el_nino": 0.40,
        "moderate_el_nino": 0.40,
        "weak_el_nino": 0.50,
        "neutral": 0.60,
        "la_nina": 0.60,
    })
