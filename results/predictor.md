# Stormwatch's own predictor: tested on the year from 2025-12-20, trained on the years before

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2872 test cases (7% with a storm); trained on 8651.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 79% | 60% | 0.36 |
| Predictor, same hit rate (alert at 13%) | 79% | 53% | 0.41 |
| Predictor, best balance (alert at 26%) | 72% | 42% | 0.47 |

Brier skill of the percentage: 0.42 (learner: trees; logistic 0.41, trees 0.42)

Signals that matter most: icon_seamless_rain (+0.042), rules (+0.039), gfs_seamless_mid_humidity (+0.039), gfs_seamless_moisture (+0.035), icon_seamless_cape (+0.028), ecmwf_ifs025_rain (+0.024)

## Tomorrow (12 to 36 hours ahead)

2888 test cases (12% with a storm); trained on 8664.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 71% | 47% | 0.43 |
| Predictor, same hit rate (alert at 22%) | 71% | 57% | 0.37 |
| Predictor, best balance (alert at 31%) | 63% | 48% | 0.40 |

Brier skill of the percentage: 0.31 (learner: trees; logistic 0.28, trees 0.31)

Signals that matter most: meteofrance_arpege_world_cape (+0.139), season_cos (+0.029), meteofrance_arpege_world_rain (+0.016), ecmwf_ifs025_rain (+0.013), gfs_seamless_instability (+0.010), rules (+0.010)
