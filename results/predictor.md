# Stormwatch's own predictor: tested on the year from 2025-12-23, trained on the years before

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
The next-12-hours alert level must catch at least 70% of storms.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2801 test cases (7% with a storm); trained on 8422.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 79% | 60% | 0.36 |
| Predictor, same hit rate (alert at 16%) | 79% | 49% | 0.45 |
| Predictor, best balance (alert at 25%) | 73% | 41% | 0.48 |
| Without satellite air, SMN 4 km rain and INUMET rain, best balance (alert at 29%) | 71% | 42% | 0.47 |

Brier skill without those sources, same moments: 0.46

Brier skill of the percentage: 0.49 (chosen: blend, recent x2; logistic, even 0.46, logistic, recent x2 0.46, trees, even 0.45, trees, recent x2 0.45, blend, even 0.48, blend, recent x2 0.48)

Calibrated: yes (a=0.8348, b=-0.1567)

Left out, set too rarely to learn from: ecmwf_ifs025_area_thunder, ecmwf_ifs025_thunder, gfs_seamless_area_thunder, gfs_seamless_thunder

Signals that matter most: icon_seamless_area_rain (+0.036), thunder_home (+0.029), gfs_seamless_mid_humidity (+0.029), icon_seamless_prev_rain (+0.027), air_clear_near (+0.023), lightning_near (+0.016)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 2302 | 1% | 1% |
| 5%-10% | 132 | 7% | 8% |
| 10%-20% | 93 | 14% | 17% |
| 20%-30% | 56 | 25% | 29% |
| 30%-50% | 74 | 39% | 34% |
| 50%-100% | 144 | 78% | 76% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| ecmwf_ifs025 | 52% | 41% | 0.38 |
| icon_seamless | 43% | 45% | 0.32 |
| upstream_airports | 29% | 55% | 0.21 |
| gfs_seamless | 22% | 23% | 0.21 |
| pressure_fall | 9% | 75% | 0.07 |

## Tomorrow (12 to 36 hours ahead)

2847 test cases (12% with a storm); trained on 5610.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 71% | 45% | 0.44 |
| Predictor, same hit rate (alert at 27%) | 70% | 45% | 0.45 |
| Predictor, best balance (alert at 48%) | 58% | 28% | 0.47 |
| Without satellite air, SMN 4 km rain and INUMET rain, best balance (alert at 37%) | 64% | 36% | 0.47 |

Brier skill without those sources, same moments: 0.43

Brier skill of the percentage: 0.44 (chosen: logistic, recent x2; logistic, even 0.42, logistic, recent x2 0.44, trees, even 0.39, trees, recent x2 0.40, blend, even 0.43, blend, recent x2 0.44)

Calibrated: no (it didn't improve the test year)

Left out, set too rarely to learn from: meteofrance_arpege_world_area_thunder, meteofrance_arpege_world_thunder

Signals that matter most: meteofrance_arpege_world_area_cape (+0.268), meteofrance_arpege_world_area_rain (+0.179), gfs_seamless_area_instability (+0.073), icon_seamless_area_rain (+0.063), air_li_up (+0.054), meteofrance_arpege_world_cape (+0.044)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 1973 | 1% | 1% |
| 5%-10% | 196 | 7% | 11% |
| 10%-20% | 195 | 14% | 21% |
| 20%-30% | 73 | 25% | 38% |
| 30%-50% | 146 | 40% | 24% |
| 50%-100% | 264 | 77% | 73% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| meteofrance_arpege_world | 54% | 39% | 0.40 |
| icon_seamless | 50% | 34% | 0.40 |
| gfs_seamless | 42% | 31% | 0.35 |
| ecmwf_ifs025 | 0% | 100% | 0.00 |

## From the app's buttons

No 'predicted storm isn't here' notes yet.
