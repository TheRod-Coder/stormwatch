# Stormwatch's own predictor: tested on the year from 2025-12-29, trained on the years before

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
The next-12-hours alert level must catch at least 70% of storms.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2703 test cases (7% with a storm); trained on 5585.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 79% | 60% | 0.36 |
| Predictor, same hit rate (alert at 22%) | 79% | 43% | 0.49 |
| Predictor, best balance (alert at 33%) | 71% | 33% | 0.53 |
| Without satellite air, SMN 4 km rain and INUMET rain, best balance (alert at 21%) | 76% | 43% | 0.48 |

Brier skill without those sources, same moments: 0.47

Without Google's WeatherNext 3, same moments: best balance (alert at 31%) 71% hits, 41% false alarms, Brier skill 0.47

Brier skill of the percentage: 0.51 (chosen: blend, even; logistic, even 0.49, logistic, recent x2 0.48, trees, even 0.45, trees, recent x2 0.45, blend, even 0.49, blend, recent x2 0.48)

Calibrated: yes (a=0.6403, b=-0.0936)

Left out, set too rarely to learn from: ecmwf_ifs025_area_thunder, ecmwf_ifs025_thunder, gfs_seamless_area_thunder, gfs_seamless_thunder

Signals that matter most: wn3_experimental_mean_sum (+0.042), wn3_experimental_p90_area (+0.041), thunder_home (+0.026), icon_seamless_prev_rain (+0.022), wn3_total_mean_area (+0.021), smnwrf_rain20 (+0.021)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 2159 | 1% | 0% |
| 5%-10% | 154 | 7% | 12% |
| 10%-20% | 109 | 14% | 11% |
| 20%-30% | 62 | 25% | 19% |
| 30%-50% | 70 | 39% | 41% |
| 50%-100% | 149 | 77% | 76% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| ecmwf_ifs025 | 51% | 40% | 0.38 |
| icon_seamless | 43% | 44% | 0.32 |
| upstream_airports | 30% | 54% | 0.22 |
| gfs_seamless | 22% | 24% | 0.20 |
| pressure_fall | 9% | 75% | 0.07 |

## Tomorrow (12 to 36 hours ahead)

2757 test cases (12% with a storm); trained on 5658.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 70% | 45% | 0.45 |
| Predictor, same hit rate (alert at 26%) | 70% | 36% | 0.50 |
| Predictor, best balance (alert at 33%) | 67% | 31% | 0.52 |
| Without satellite air, SMN 4 km rain and INUMET rain, best balance (alert at 39%) | 59% | 31% | 0.47 |

Brier skill without those sources, same moments: 0.42

Without Google's WeatherNext 3, same moments: best balance (alert at 42%) 56% hits, 27% false alarms, Brier skill 0.45

Brier skill of the percentage: 0.48 (chosen: logistic, recent x2; logistic, even 0.48, logistic, recent x2 0.48, trees, even 0.41, trees, recent x2 0.44, blend, even 0.45, blend, recent x2 0.47)

Calibrated: no (it didn't improve the test year)

Left out, set too rarely to learn from: meteofrance_arpege_world_area_thunder, meteofrance_arpege_world_thunder

Signals that matter most: meteofrance_arpege_world_area_cape (+0.157), wn3_imerg_p90_sum (+0.125), meteofrance_arpege_world_area_rain (+0.108), wn3_total_p90_sum (+0.090), wn3_experimental_p90_area (+0.082), meteofrance_arpege_world_rain (+0.068)

Does the percentage mean what it says? (test year)

| Stated chance | Times | Average stated | Storm really came |
| --- | --- | --- | --- |
| 0%-5% | 2103 | 1% | 2% |
| 5%-10% | 138 | 7% | 21% |
| 10%-20% | 98 | 14% | 17% |
| 20%-30% | 78 | 25% | 22% |
| 30%-50% | 92 | 40% | 38% |
| 50%-100% | 248 | 80% | 78% |

Scoreboard: each source on its own (test year)

| Source | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| meteofrance_arpege_world | 53% | 37% | 0.41 |
| icon_seamless | 49% | 34% | 0.40 |
| gfs_seamless | 41% | 29% | 0.35 |
| ecmwf_ifs025 | 0% | 100% | 0.00 |

## From the app's buttons

No 'predicted storm isn't here' notes yet.
