# Stormwatch's own predictor: tested on 2026, trained on 2023-2025

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2776 test cases (7% with a storm); trained on 8741.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 80% | 60% | 0.37 |
| Predictor, same hit rate (alert at 12%) | 80% | 57% | 0.39 |
| Predictor, best balance (alert at 37%) | 62% | 38% | 0.45 |

Brier skill of the percentage: 0.40

Strongest signals: icon_seamless_rain (+0.62), lightning_mid (+0.51), icon_seamless_cape (+0.45), rules (+0.36), lightning_near (+0.32), ecmwf_ifs025_rain (+0.26)

## Tomorrow (12 to 36 hours ahead)

2792 test cases (12% with a storm); trained on 8760.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 73% | 45% | 0.46 |
| Predictor, same hit rate (alert at 17%) | 73% | 52% | 0.41 |
| Predictor, best balance (alert at 31%) | 67% | 45% | 0.43 |

Brier skill of the percentage: 0.31

Strongest signals: ecmwf_ifs025_rain (+0.57), rules (+0.55), gfs_seamless_cape (-0.52), gfs_seamless_instability (+0.35), gfs_seamless_rain (+0.33), season_cos (+0.19)
