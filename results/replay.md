# Storm replay: Carrasco airport, 2023-01-01 to 2026-12-18

379 three-hour windows with thunder, out of 11573 with reports.
Hit rate = share of thunder windows warned (within 3 h). False alarms = share of warnings with no thunder.

## Latest forecasts (0 to about 12 h ahead)

| Signal | Models agreeing | Hit rate | False alarms | Score (CSI) |
| --- | --- | --- | --- | --- |
| thunder forecast, or CAPE >= 250 or lifted index <= 0, with rain >= 5 mm in 3 h | 1 of 3 | 58% | 32% | 0.47 |
| thunder forecast, or CAPE >= 250 or lifted index <= 0, with rain >= 2 mm in 3 h | 1 of 3 | 67% | 40% | 0.47 |
| thunder forecast, or CAPE >= 250 or lifted index <= -2, with rain >= 5 mm in 3 h | 1 of 3 | 57% | 32% | 0.47 |
| thunder forecast, or CAPE >= 250 or lifted index <= -2, with rain >= 2 mm in 3 h | 1 of 3 | 65% | 39% | 0.47 |
| thunder forecast, or CAPE >= 500 or lifted index <= -2, with rain >= 2 mm in 3 h | 1 of 3 | 59% | 37% | 0.45 |
| thunder forecast, or CAPE >= 500 or lifted index <= 0, with rain >= 2 mm in 3 h | 1 of 3 | 61% | 39% | 0.45 |
| thunder forecast, or CAPE >= 500 or lifted index <= 0, with rain >= 5 mm in 3 h | 1 of 3 | 55% | 33% | 0.45 |
| thunder forecast, or CAPE >= 500 or lifted index <= -2, with rain >= 5 mm in 3 h | 1 of 3 | 54% | 33% | 0.44 |
| thunder forecast, or CAPE >= 1000 or lifted index <= 0, with rain >= 2 mm in 3 h | 1 of 3 | 58% | 39% | 0.44 |
| thunder forecast, or CAPE >= 250 or lifted index <= -2, with rain >= 1 mm in 3 h | 1 of 3 | 68% | 44% | 0.44 |
| model forecasts a thunderstorm | 1 of 3 | 47% | 37% | 0.39 |
| model forecasts a thunderstorm | 2 of 3 | 3% | 0% | 0.03 |
| model forecasts a thunderstorm | 3 of 3 | 0% | 0% | 0.00 |

## Day-before forecasts (24 to 48 h ahead)

| Signal | Models agreeing | Hit rate | False alarms | Score (CSI) |
| --- | --- | --- | --- | --- |
| thunder forecast, or CAPE >= 500 or lifted index <= 0, with rain >= 1 mm in 3 h | 1 of 3 | 42% | 44% | 0.32 |
| thunder forecast, or CAPE >= 1000 or lifted index <= 0, with rain >= 1 mm in 3 h | 1 of 3 | 42% | 44% | 0.32 |
| thunder forecast, or CAPE >= 250 or lifted index <= 0, with rain >= 1 mm in 3 h | 1 of 3 | 42% | 44% | 0.32 |
| thunder forecast, or CAPE >= 250 or lifted index <= 0, with rain >= 2 mm in 3 h | 1 of 3 | 39% | 41% | 0.31 |
| thunder forecast, or CAPE >= 500 or lifted index <= 0, with rain >= 2 mm in 3 h | 1 of 3 | 39% | 41% | 0.31 |
| thunder forecast, or CAPE >= 1000 or lifted index <= 0, with rain >= 2 mm in 3 h | 1 of 3 | 39% | 41% | 0.31 |
| thunder forecast, or CAPE >= 500 or lifted index <= 0, with rain >= 0.5 mm in 3 h | 1 of 3 | 44% | 48% | 0.31 |
| thunder forecast, or CAPE >= 1000 or lifted index <= 0, with rain >= 0.5 mm in 3 h | 1 of 3 | 44% | 48% | 0.31 |
| thunder forecast, or CAPE >= 250 or lifted index <= 0, with rain >= 0.5 mm in 3 h | 1 of 3 | 44% | 48% | 0.30 |
| thunder forecast, or CAPE >= 250 or lifted index <= -2, with rain >= 1 mm in 3 h | 1 of 3 | 37% | 44% | 0.29 |
| model forecasts a thunderstorm | 1 of 3 | 30% | 40% | 0.26 |
| model forecasts a thunderstorm | 2 of 3 | 0% | 0% | 0.00 |
| model forecasts a thunderstorm | 3 of 3 | 0% | 0% | 0.00 |
## Each model alone (best signal for that model)

| Lead | Model | Windows with data | Best signal | Hit rate | False alarms | CSI |
| --- | --- | --- | --- | --- | --- | --- |
| short | ecmwf_ifs025 | 8321 (cape 8146, lifted_index 0, weather_code 3148) | CAPE >= 250 J/kg and rain >= 1 mm in 3 h | 42% | 40% | 0.32 |
| short | gfs_seamless | 11584 (cape 11584, lifted_index 11584, weather_code 5946) | lifted index <= 0 and rain >= 1 mm in 3 h | 42% | 36% | 0.36 |
| short | icon_seamless | 11584 (cape 11584, lifted_index 0, weather_code 11584) | thunder forecast, or CAPE >= 250 or lifted index <= 0, with rain >= 1 mm in 3 h | 52% | 39% | 0.41 |
| short | ecmwf_aifs025_single | 5360 (cape 0, lifted_index 0, weather_code 5360) | model forecasts a thunderstorm | 0% | 0% | 0.00 |
| day1 | ecmwf_ifs025 | 8393 (cape 0, lifted_index 0, weather_code 0) | model forecasts a thunderstorm | 0% | 0% | 0.00 |
| day1 | gfs_seamless | 8516 (cape 8516, lifted_index 8516, weather_code 5938) | lifted index <= 0 and rain >= 0.1 mm in 3 h | 41% | 54% | 0.27 |
| day1 | icon_seamless | 8516 (cape 0, lifted_index 0, weather_code 8516) | model forecasts a thunderstorm | 30% | 40% | 0.26 |
| day1 | ecmwf_aifs025_single | 5354 (cape 0, lifted_index 0, weather_code 0) | model forecasts a thunderstorm | 0% | 0% | 0.00 |
| day1 | ukmo_global_deterministic_10km | 6539 (cape 5773, lifted_index 0, weather_code 5032) | CAPE >= 250 J/kg and rain >= 0.5 mm in 3 h | 17% | 59% | 0.14 |
| day1 | meteofrance_arpege_world | 8487 (cape 8487, lifted_index 0, weather_code 8487) | CAPE >= 500 J/kg and rain >= 0.5 mm in 3 h | 46% | 44% | 0.34 |
| day1 | gem_global | 8517 (cape 6432, lifted_index 0, weather_code 8503) | CAPE >= 250 J/kg and rain >= 0.5 mm in 3 h | 22% | 58% | 0.17 |
## Adding one more model to the current three (live rule, any 1 model)

| Lead | Models | Hit rate | False alarms | CSI |
| --- | --- | --- | --- | --- |
| short | current three | 67% | 40% | 0.47 |
| short | + ecmwf_aifs025_single | 67% | 40% | 0.47 |
| day1 | current three | 42% | 44% | 0.32 |
| day1 | + ecmwf_aifs025_single | 42% | 44% | 0.32 |
| day1 | + ukmo_global_deterministic_10km | 44% | 47% | 0.32 |
| day1 | + meteofrance_arpege_world | 54% | 46% | 0.36 |
| day1 | + gem_global | 44% | 48% | 0.31 |

## Upstream airports: thunder 1 to 12 h before Carrasco

Of 164 storms at Carrasco, 90% had thunder at one of these airports 1 to 12 h earlier (median head start 8.0 h).

| Airport | Thunder episodes | Carrasco storms it preceded | Its episodes followed by Carrasco thunder |
| --- | --- | --- | --- |
| Aeroparque (SABE) | 156 | 48% | 50% |
| Ezeiza (SAEZ) | 150 | 44% | 51% |
| San Fernando (SADF) | 148 | 42% | 49% |
| Rosario (SAAR) | 220 | 37% | 27% |
| Mar del Plata (SAZM) | 156 | 33% | 31% |
| Colonia (SUCA) | 118 | 31% | 44% |
| Laguna del Sauce (SULS) | 174 | 20% | 26% |
| Durazno (SUDU) | 130 | 18% | 26% |
| Santa Fe (SAAV) | 122 | 17% | 21% |
| Salto (SUSO) | 164 | 17% | 17% |
| Paraná (SAAP) | 111 | 13% | 21% |
| Gualeguaychú (SAAG) | 53 | 11% | 36% |
| Concordia (SAAC) | 93 | 9% | 17% |
| Pelotas (SBPK) | 174 | 8% | 7% |
