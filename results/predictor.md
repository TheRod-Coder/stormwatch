# Stormwatch's own predictor: tested on 2026, trained on 2023-2025

Hit rate = share of storm periods it flagged. False alarms = share of its flags with no storm.
Brier skill: 0 = no better than always saying the average, 1 = perfect.

## Next 12 hours

2792 test cases (7% with a storm); trained on 8760.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 80% | 60% | 0.36 |
| Predictor, same hit rate (alert at 12%) | 81% | 58% | 0.38 |
| Predictor, best balance (alert at 28%) | 65% | 49% | 0.40 |

Brier skill of the percentage: 0.32

Strongest signals: icon_seamless_rain (+0.64), icon_seamless_cape (+0.49), thunder_home (+0.40), gfs_seamless_instability (+0.33), ecmwf_ifs025_rain (+0.28), thunder_near_upstream (+0.23)

## Tomorrow (12 to 36 hours ahead)

2792 test cases (12% with a storm); trained on 8760.

| | Hit rate | False alarms | CSI |
| --- | --- | --- | --- |
| Today's rules | 73% | 45% | 0.46 |
| Predictor, same hit rate (alert at 16%) | 73% | 59% | 0.35 |
| Predictor, best balance (alert at 34%) | 59% | 45% | 0.40 |

Brier skill of the percentage: 0.30

Strongest signals: ecmwf_ifs025_rain (+0.55), gfs_seamless_cape (-0.52), gfs_seamless_instability (+0.47), gfs_seamless_rain (+0.43), icon_seamless_thunder (+0.24), season_cos (+0.23)
