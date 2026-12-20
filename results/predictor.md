# Stormwatch's own predictor: tested on the year from 2025-12-20, trained on the years before

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2872 test cases (7% with a storm); trained on 8651.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 79% | 60% | 0.36 |
| Predictor, same hit rate (alert at 16%) | 79% | 47% | 0.46 |
| Predictor, best balance (alert at 22%) | 70% | 42% | 0.46 |

Brier skill of the percentage: 0.44 (chosen: trees, recent x2; logistic, even 0.43, logistic, recent x2 0.43, trees, even 0.43, trees, recent x2 0.44)

Calibrated: yes (a=0.7815, b=-0.5221)

Signals that matter most: gfs_seamless_shear (+0.033), rules (+0.032), gfs_seamless_mid_humidity (+0.031), icon_seamless_area_rain (+0.024), gfs_seamless_moisture (+0.022), ecmwf_ifs025_area_cape (+0.021)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 2378 | 1% | 1% |
| 5%-10% | 126 | 7% | 13% |
| 10%-20% | 107 | 14% | 18% |
| 20%-30% | 67 | 25% | 34% |
| 30%-50% | 79 | 39% | 46% |
| 50%-100% | 115 | 73% | 75% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| ecmwf_ifs025 | 51% | 42% | 0.37 |
| icon_seamless | 42% | 45% | 0.31 |
| upstream_airports | 29% | 55% | 0.22 |
| gfs_seamless | 22% | 22% | 0.21 |
| pressure_fall | 9% | 75% | 0.07 |

## Tomorrow (12 to 36 hours ahead)

2888 test cases (12% with a storm); trained on 8664.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 71% | 47% | 0.43 |
| Predictor, same hit rate (alert at 15%) | 71% | 52% | 0.40 |
| Predictor, best balance (alert at 31%) | 57% | 33% | 0.44 |

Brier skill of the percentage: 0.38 (chosen: trees, recent x2; logistic, even 0.31, logistic, recent x2 0.33, trees, even 0.32, trees, recent x2 0.36)

Calibrated: yes (a=0.7254, b=-0.817)

Signals that matter most: meteofrance_arpege_world_area_cape (+0.157), ecmwf_ifs025_area_rain (+0.054), ecmwf_ifs025_rain (+0.047), meteofrance_arpege_world_cape (+0.043), rules (+0.038), season_sin (+0.022)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 1869 | 1% | 2% |
| 5%-10% | 330 | 7% | 12% |
| 10%-20% | 281 | 14% | 21% |
| 20%-30% | 117 | 25% | 17% |
| 30%-50% | 123 | 40% | 50% |
| 50%-100% | 168 | 71% | 79% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| meteofrance_arpege_world | 54% | 41% | 0.39 |
| icon_seamless | 50% | 37% | 0.39 |
| gfs_seamless | 42% | 34% | 0.35 |
| ecmwf_ifs025 | 0% | 100% | 0.00 |

## From the app's buttons

No 'predicted storm isn't here' notes yet.
