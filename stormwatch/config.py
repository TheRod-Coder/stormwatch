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
    storm_cape: float = 1000.0          # J/kg of storm energy, guess
    storm_precip: float = 2.0           # mm over the 3-hour window, guess
    base_threshold: float = 0.60        # share of runs needed to warn, normal season

    # Layer 3: satellite lightning (GOES-19 GLM).
    watch_radius_km: float = 400.0
    recent_minutes: int = 10
    earlier_minutes: tuple = (40, 50)   # minutes ago, used to measure storm motion
    max_storm_speed_kmh: float = 110.0
    overhead_km: float = 30.0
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
