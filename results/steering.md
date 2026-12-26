# Steering winds in the storm tracker, replayed

About 10,300 hours with lightning within 400 km of Montevideo, January 2023 to December 18, 2026, using every 20-second
GOES lightning file. Winds come from GFS runs at least 5 hours old, as they would be live. A storm "arrives" when two
flashes fall within 30 km of home inside 10 minutes, after an hour without. The app's own code was run every 5 minutes,
as it runs live. The motion weights were first tested on years left out of their fitting (same picture); the numbers
below use the final weights, fitted on all years.

| | Lightning movement only (before) | With steering winds |
|---|---|---|
| Median error of the arrival time (same moments) | 0.96 h | 0.71 h |
| "Arrives within 3 h" was right | 33% | 59% |
| Moments up to 3 h before an arrival that were flagged | 48% | 47% |

Alerts, counting the lightning rules together with our own prediction at 15% (256 arrivals). False alerts are only
counted while there is lightning within 400 km:

| | Growing within 150 km (before) | Growing and path within 100 km, or arrival within 3 h |
|---|---|---|
| Storms warned 1 h / 2 h / 3 h ahead | 93% / 90% / 86% | 93% / 89% / 85% |
| False alerts a year | 61.8 | 57.5 |

- Checked every 30 minutes instead, the saving was about 8 false alerts a year (63.0 to 55.2). Checking every 5 minutes
  gives both rules more chances to fire, and the gap narrows to about 4. Fewer in every year.
- The 1.3 speed factor and the 100 km and 3 h limits were chosen on these same storms, so live gains may be smaller.
- Steering winds alone, without the lightning's movement or the sideways drift, were right less often (50% at 3 h).
- It can't help with storms that form right overhead.
