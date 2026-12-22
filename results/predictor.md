# Stormwatch's own predictor: tested on the year from 2025-12-22, trained on the years before

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
The next-12-hours alert level must catch at least 70% of storms.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2801 test cases (7% with a storm); trained on 8422.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 79% | 60% | 0.36 |
| Predictor, same hit rate (alert at 16%) | 79% | 49% | 0.45 |
| Predictor, best balance (alert at 24%) | 71% | 42% | 0.47 |
| Without satellite air and SMN 4 km rain, best balance (alert at 29%) | 70% | 42% | 0.47 |

Brier skill without those two sources, same moments: 0.46

Brier skill of the percentage: 0.47 (chosen: blend, recent x2; logistic, even 0.45, logistic, recent x2 0.45, trees, even 0.43, trees, recent x2 0.45, blend, even 0.46, blend, recent x2 0.47)

Calibrated: yes (a=0.8009, b=-0.2323)

Signals that matter most: gfs_seamless_mid_humidity (+0.036), icon_seamless_area_rain (+0.026), icon_seamless_area_thunder (+0.023), air_clear_near (+0.023), ecmwf_ifs025_area_rain (+0.022), icon_seamless_cape (+0.020)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 2304 | 1% | 1% |
| 5%-10% | 133 | 7% | 8% |
| 10%-20% | 93 | 15% | 22% |
| 20%-30% | 69 | 25% | 28% |
| 30%-50% | 70 | 40% | 41% |
| 50%-100% | 132 | 77% | 75% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| ecmwf_ifs025 | 52% | 41% | 0.38 |
| icon_seamless | 43% | 45% | 0.32 |
| upstream_airports | 29% | 55% | 0.21 |
| gfs_seamless | 22% | 23% | 0.21 |
| pressure_fall | 9% | 75% | 0.07 |

## Tomorrow (12 to 36 hours ahead)

2855 test cases (12% with a storm); trained on 8641.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 71% | 45% | 0.44 |
| Predictor, same hit rate (alert at 21%) | 71% | 53% | 0.39 |
| Predictor, best balance (alert at 46%) | 58% | 30% | 0.46 |
| Without satellite air and SMN 4 km rain, best balance (alert at 34%) | 55% | 31% | 0.45 |

Brier skill without those two sources, same moments: 0.39

Brier skill of the percentage: 0.41 (chosen: trees, recent x2; logistic, even 0.33, logistic, recent x2 0.35, trees, even 0.39, trees, recent x2 0.41, blend, even 0.39, blend, recent x2 0.41)

Calibrated: no (it didn't improve the test year)

Signals that matter most: meteofrance_arpege_world_area_cape (+0.111), season_cos (+0.056), gfs_seamless_area_cape (+0.023), air_clear_near (+0.019), season_sin (+0.015), ecmwf_ifs025_area_rain (+0.011)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 1876 | 1% | 1% |
| 5%-10% | 252 | 7% | 12% |
| 10%-20% | 205 | 14% | 23% |
| 20%-30% | 132 | 24% | 12% |
| 30%-50% | 137 | 40% | 28% |
| 50%-100% | 253 | 80% | 74% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| meteofrance_arpege_world | 54% | 39% | 0.40 |
| icon_seamless | 50% | 34% | 0.40 |
| gfs_seamless | 42% | 31% | 0.35 |
| ecmwf_ifs025 | 0% | 100% | 0.00 |

## From the app's buttons

No 'predicted storm isn't here' notes yet.
