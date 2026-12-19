# Storm replay: Carrasco airport, 2023-01-01 to 2026-12-17

379 three-hour windows with thunder, out of 11565 with reports.
Hit rate = share of thunder windows warned (within 3 h). False alarms = share of warnings with no thunder.

## Latest forecasts (0 to about 12 h ahead)

| Signal | Models agreeing | Hit rate | False alarms | Score (CSI) |
| --- | --- | --- | --- | --- |
| CAPE >= 250 J/kg and rain >= 2 mm in 3 h | 1 of 3 | 52% | 35% | 0.41 |
| CAPE >= 250 J/kg and rain >= 1 mm in 3 h | 1 of 3 | 57% | 44% | 0.39 |
| model forecasts a thunderstorm | 1 of 3 | 47% | 37% | 0.39 |
| lifted index <= 0 and rain >= 1 mm in 3 h | 1 of 3 | 42% | 36% | 0.36 |
| lifted index <= 0 and rain >= 0.5 mm in 3 h | 1 of 3 | 47% | 44% | 0.35 |
| CAPE >= 250 J/kg and rain >= 0.5 mm in 3 h | 1 of 3 | 61% | 52% | 0.35 |
| CAPE >= 250 J/kg and rain >= 5 mm in 3 h | 1 of 3 | 36% | 15% | 0.35 |
| CAPE >= 500 J/kg and rain >= 1 mm in 3 h | 1 of 3 | 44% | 41% | 0.34 |
| CAPE >= 500 J/kg and rain >= 2 mm in 3 h | 1 of 3 | 37% | 32% | 0.33 |
| CAPE >= 500 J/kg and rain >= 0.5 mm in 3 h | 1 of 3 | 47% | 51% | 0.32 |
| model forecasts a thunderstorm | 2 of 3 | 3% | 0% | 0.03 |
| model forecasts a thunderstorm | 3 of 3 | 0% | 0% | 0.00 |

## Day-before forecasts (24 to 48 h ahead)

| Signal | Models agreeing | Hit rate | False alarms | Score (CSI) |
| --- | --- | --- | --- | --- |
| lifted index <= 0 and rain >= 0.1 mm in 3 h | 1 of 3 | 41% | 54% | 0.27 |
| lifted index <= 0 and rain >= 0.5 mm in 3 h | 1 of 3 | 35% | 48% | 0.27 |
| model forecasts a thunderstorm | 1 of 3 | 30% | 40% | 0.26 |
| lifted index <= 0 and rain >= 1 mm in 3 h | 1 of 3 | 30% | 41% | 0.26 |
| lifted index <= -1 and rain >= 0.1 mm in 3 h | 1 of 3 | 31% | 53% | 0.23 |
| lifted index <= -1 and rain >= 0.5 mm in 3 h | 1 of 3 | 26% | 46% | 0.22 |
| lifted index <= 0 and rain >= 2 mm in 3 h | 1 of 3 | 23% | 35% | 0.22 |
| lifted index <= -2 and rain >= 0.1 mm in 3 h | 1 of 3 | 25% | 51% | 0.20 |
| CAPE >= 250 J/kg and rain >= 0.1 mm in 3 h | 1 of 3 | 26% | 56% | 0.20 |
| lifted index <= -1 and rain >= 1 mm in 3 h | 1 of 3 | 22% | 42% | 0.19 |
| model forecasts a thunderstorm | 2 of 3 | 0% | 0% | 0.00 |
| model forecasts a thunderstorm | 3 of 3 | 0% | 0% | 0.00 |
## Each model alone (best signal for that model)

| Lead | Model | Windows with data | Best signal | Hit rate | False alarms | CSI |
| --- | --- | --- | --- | --- | --- | --- |
| short | ecmwf_ifs025 | 8313 (cape 8138, lifted_index 0, weather_code 3140) | CAPE >= 250 J/kg and rain >= 1 mm in 3 h | 42% | 40% | 0.32 |
| short | gfs_seamless | 11576 (cape 11576, lifted_index 11576, weather_code 5938) | lifted index <= 0 and rain >= 1 mm in 3 h | 42% | 36% | 0.36 |
| short | icon_seamless | 11576 (cape 11576, lifted_index 0, weather_code 11576) | model forecasts a thunderstorm | 46% | 36% | 0.39 |
| day1 | ecmwf_ifs025 | 8385 (cape 0, lifted_index 0, weather_code 0) | model forecasts a thunderstorm | 0% | 0% | 0.00 |
| day1 | gfs_seamless | 8508 (cape 8508, lifted_index 8508, weather_code 5930) | lifted index <= 0 and rain >= 0.1 mm in 3 h | 41% | 54% | 0.27 |
| day1 | icon_seamless | 8508 (cape 0, lifted_index 0, weather_code 8508) | model forecasts a thunderstorm | 30% | 40% | 0.26 |
