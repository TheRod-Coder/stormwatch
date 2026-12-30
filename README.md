# Stormwatch (prototype)

Early storm warnings for Montevideo, built for a dog with epilepsy who suffers during storms.
It combines three free, live layers:

1. **Season**: El Nino strength from NOAA CPC's monthly index. A moderate or strong El Nino lowers the warning threshold.
2. **Next 48 hours**: Open-Meteo ensemble forecasts (ECMWF 51 runs, GFS 31, ICON 40). The share of runs showing
   a storm (CAPE >= 1000 J/kg and rain >= 1 mm in an hour) in each 3-hour window is the storm probability.
2b. **Storm ingredients**: ECMWF, GFS and ICON forecasts of thunder, storm energy (CAPE) and instability
   (lifted index) with rain. Thresholds come from the replay test (`results/replay.md`): replaying 2023 to 2026
   against thunder reports at Carrasco airport. Under 12 h ahead, one model signalling warned 67% of storms with
   40% false alarms. A day ahead it's 42% and 44%, so that only raises a watch.
2c. **Upstream airports** (Iowa State METAR archive): thunder at 17 airports in Uruguay, Argentina and southern
   Brazil, pressure falls at Carrasco, strong gusts. In the 2023-2026 replay, 90% of Carrasco storms had thunder at one
   of them 1 to 12 h earlier (median 8 h), but most airports' storms don't reach Montevideo. The Buenos Aires
   airports (Ezeiza, Aeroparque, San Fernando) and Colonia are best: about half of their storms reached
   Montevideo within 12 h, so they raise a watch.
2d. **Satellite cloud tops** (GOES-19 band 13, experimental): cloud tops at -30 C or colder that cooled 8 K or more in
   30 min within 150 km, a sign of storms building before their first lightning.
2e. **SMN Argentina warnings** (public CAP feed, CC BY 4.0): storm-related warnings within 300 km. The feed is
   undocumented and may change.
2f. **Met Office lightning chance** (free open data on AWS, no key, CC BY-SA 4.0): the Met Office's blended
   forecast of the chance of lightning in Montevideo per 3 hours, out to 45 h. 30% or more raises a watch (a warning
   within 12 h). On its 30-day archive it had Brier skill 0.24 within 12 h; see `results/metoffice.md`. The
   "Met Office history" workflow saves it weekly, since the bucket keeps only 30 days.
2g. **Radar** on the map from RainViewer (free for personal use, credited).
2h. **Tomorrow.io thunderstorm chance** (free plan, needs a free key in the `TOMORROW_API_KEY` secret;
   skipped without one): hourly thunderstorm probability for the next 48 h, asked every 30 minutes
   (48 of the 500 free daily calls). Watched only: shown on the page and logged as `tomorrow_max_12h`,
   but it does not change the alert level until its live record is scored against Carrasco thunder.
2i. **Air ready for storms** (GOES-19 stability and moisture products, `airmass.py`): storm energy, instability and water in
   the air near home and up to 500 km west, where the sky is clear. An input to Stormwatch's own predictor.
2j. **SMN Argentina 4 km model** (free on AWS, CC BY 2.5 AR, `smn_wrf.py`): hourly rain near Montevideo from the 00 and
   12 UTC runs, read twice a day. An input to Stormwatch's own predictor.
2k. **INUMET rain gauges** (Uruguay's open data licence, `inumet.py`): hourly rain at six automatic stations. An input to
   Stormwatch's own predictor.
2l. **Google WeatherNext 3** (AI weather model through Google Earth Engine, `weathernext.py`): hourly rain from 64 versions
   of each forecast, a new run every hour. Needs a free non-commercial Earth Engine project with WeatherNext access, and its
   service account key in the `EARTH_ENGINE_KEY` secret; skipped without one. An input to Stormwatch's own predictor only.
   Google's terms allow publishing our own storm chance but not its forecasts, so `status.json` holds only an encrypted copy
   and `predictor_inputs` leaves its inputs out. Google calls the data experimental and not approved for real-world use.
3. **Storms on their way**: GOES-19 satellite lightning (NOAA open data on AWS) within 400 km. Flashes are grouped
   into storms. Each storm's path comes from the winds that steer it (NOAA GFS on AWS, no key), a sideways drift and a
   little of the lightning's own movement over 40 minutes (`steering.py`, tested in `results/steering.md`). If the winds
   can't be read, the lightning's movement alone is used.

Levels: `clear`, `watch` (storm likely in 12 to 48 h), `warning` (our own prediction gives 15% or more for the next 12 h, a storm likely within 12 h, lightning growing
within 150 km from a storm whose path passes within 100 km, or a storm due within 3 h), `imminent` (lightning growing within 60 km, or lightning within 30 km).

A separate **heads-up** goes out, at most about once a day between 7:00 and 23:00, when our own prediction gives 25% or more for
12 to 36 h ahead and no warning is on. Replaying 117 storms (2024 to 2026, each year held out), 90% got one 6 h or more ahead,
for about 86 heads-ups a year, 33 of them wrong.

What the phone says (`headline.py`): a `warning` is the alert to act on ("time to prepare your dog"), with the chance and when
the first storm is due. An `imminent` alert names only the nearest storm and when it is due, plus another one if that is due
within 3 h. Every arrival time is tied to its own storm. The page keeps the full list.

Lessons from the Dec 19-20 2026 false alarm (`results/tracker.md`): the storm tracker's "arrival in X h" was right
only 12% of the time for a storm within 2 h, because storm centres jump when cells grow or die and storms passing
50 to 100 km away also get closer for a while. That version no longer raises the level; "more lightning close by than
40 minutes ago" does (right twice as often, and it caught more storms). Forecast models alone also kept promising
storms that missed: when Stormwatch's own predictor is under its alert level for the next 12 h, a model-only
"storm within 12 h" is a watch, not a warning.

## How it runs online

- `.github/workflows/check.yml` runs the check every 5 minutes on GitHub Actions (free for public repositories).
  It publishes `status.json` to the `data` branch and sends WhatsApp alerts when the level changes.
- `.github/workflows/pages.yml` publishes the web page in `site/` to GitHub Pages. The page reads the live
  `status.json` and refreshes every minute.

### One-time setup (Rod)

1. **WhatsApp key (CallMeBot):** save +34 613 01 49 37 in your contacts, then send it the WhatsApp message
   `I allow callmebot to send me messages`. It replies with your API key.
2. **Secrets:** in the repository on GitHub, open Settings > Secrets and variables > Actions, and add:
   - `CALLMEBOT_PHONE`: your number with country code, e.g. +598...
   - `CALLMEBOT_APIKEY`: the key from step 1
   - `STORMWATCH_LAT` and `STORMWATCH_LON`: your home location (optional; default is central Montevideo).
     The public page only shows it rounded to about 10 km.
3. **Web page:** Settings > Pages > Source: GitHub Actions.

4. **Reliable 5-minute checks (cron-job.org):** GitHub's own schedule can lag by an hour or more, so a free
   cron-job.org job starts the check every 5 minutes through GitHub's API, using a GitHub token that can only
   run this repository's workflows. Steps are in the project thread; the request it sends is:
   `POST https://api.github.com/repos/TheRod-Coder/stormwatch/actions/workflows/check.yml/dispatches`
   with headers `Accept: application/vnd.github+json`, `Authorization: Bearer <token>`,
   `X-GitHub-Api-Version: 2022-11-28` and body `{"ref":"main"}`.

To test alerts: Actions > Storm check > Run workflow, tick "Only send a test alert (WhatsApp and phone)".

### Install as a phone app

The web page is an installable app. Open it on the phone, then:
- **Android (Chrome):** menu > "Add to Home screen" or "Install app".
- **iPhone (Safari):** Share > "Add to Home Screen". Needs iOS 16.4 or later for alerts.

### Phone alerts (free, iPhone and Android)

1. In Settings > Secrets and variables > Actions, add `PUSH_SECRET`: any long random text (40+ characters).
   It is never shown anywhere. Changing it later means enabling alerts on the phone again.
2. Wait for the next storm check (up to 5 minutes), then open Stormwatch **from the Home Screen** and tap
   **Enable storm alerts**, then **Allow**.
3. The app shows a phone code. Copy it into a secret named `PUSH_SUBSCRIPTIONS`
   (for several phones, one code per line).
4. Test it: Actions > Storm check > Run workflow > tick "Only send a test alert (WhatsApp and phone)".

Phone alerts can't ring through silent mode or Focus. If a phone stops getting them, the page's error list says
so: tap Enable storm alerts again and update the secret.

Alert rules: a message when the level rises; an "all clear" when it drops back to clear after a warning;
the level must stay lower for an hour before it counts as dropped, so a flickering storm doesn't spam you.

## Run locally

```
pip install -r requirements.txt
python -m stormwatch            # Montevideo
python -m stormwatch --lat -34.88 --lon -56.05 --json
python -m stormwatch --out out/status.json --state state.json   # what the workflow runs (add --notify to send)
python -m pytest -q tests
```

## Replay test

`python -m stormwatch.replay --start 2023-01-01 --out results` (or run the "Storm replay" workflow).
It needs Open-Meteo's archive APIs and Iowa State's METAR archive.

## Stormwatch's own predictor

`stormwatch/predictor.py` learns one percentage for "storm in the next 12 hours" and one for "tomorrow" from past
storms: thunder at Carrasco, satellite lightning within 20 km, and ⛈️ taps in the app. Its inputs are the forecast
models, extra storm ingredients from GFS and ICON (moisture, shear, northerly flow), upstream airports, Carrasco's
pressure and satellite lightning movement. It tries a logistic regression and boosted decision trees and keeps the
one that tests better on the most recent year. Results: `results/predictor.md`. It is shown on the page, and it
raises a warning by itself from a 15% chance in the next 12 hours (`own_warning_chance` in `config.py`).

Why 15%: storms that grow within hours, like Dec 21 2026, are often missed by every single forecast model. Replaying 167
storms from 2023 to 2026, each year with a predictor trained on the others, this warned 70% of storms 6 h or more ahead
instead of 50%, and 85% instead of 73% at 3 h, for 46 false alerts a year instead of 42 and about 300 more hours under
warning a year. The replay leaves out the Met Office, SMN and airport watches. Recheck it after a big retraining.

Rechecked in Dec 2026 with Google's WeatherNext 3 as an input: on 120 storms from 2024 to 2026, the predictor's own
warnings at 15% came 6 h or more ahead for 90% of storms instead of 82%, for 31 false alerts a year instead of 29. This
count leaves out every other trigger, so it can't be compared with the numbers above.

- Retrained on the 3rd of each month by the "Monthly predictor retraining" workflow, which keeps the old model if
  the new one tests clearly worse. It can also be run by hand from the Actions tab.
- If the satellite air data, the SMN 4 km model or INUMET's rain is missing, a backup ("basic") model trained without them answers instead.
- If only Google's WeatherNext is missing, the "backup" model answers: the same predictor without it. In `status.json` a chance
  marked `backup` or `basic` came from one of these.
- Their history is in `results/airmass.json.gz`, `results/smn_wrf.json.gz`, `results/inumet.json.gz` and `results/weathernext.json.gz` (past forecasts by
  Google WeatherNext 3, CC BY 4.0, reduced to the predictor's inputs); the monthly retraining adds the newest.
- Checked and left out (Dec 2026): Blitzortung (its terms ban storm warning systems); INPE's LightningCast maps (Brazil;
  promising, but republishing needs INPE's permission); INPE's Canguçu radar (only reaches northeast Uruguay).
- Training starts in 2023 for the next 12 hours and in January 2024 for tomorrow, when Open-Meteo's archive of day-ahead
  forecasts begins. 2021 and 2022 were tested in Dec 2026 and gave no clear gain. Each retraining only downloads what is new.
- Inputs set in fewer than about 200 past cases (such as "ECMWF forecasts thunder", 9 cases) are left out: too few to
  learn from, and one had learned to lower the storm chance.
- The inputs behind the live chances are in `status.json` (`predictor_inputs`), and when the next-12-hours chance moves
  by 10 points or more between checks, `log.jsonl` records which inputs changed.
- Once there are enough 🐕 taps, it also learns when your dog tends to get nervous.
- Forecasting math it uses (Dec 2026):
  - **Area check**: each model's stormiest values at four points about 50 km away (`replay.AREA`), because models
    often put a storm tens of km off.
    These are reused for up to an hour, and fetched again as soon as a new model run arrives.
  - **Run-to-run check**: for the next 12 h, the run about a day earlier for the same hours, and whether both
    show the storm.
  - **Calibration**: Platt scaling learned without the test year, kept only if it improves the test year, so a
    stated 30% means about 30%. `results/predictor.md` has the reliability table.
  - **Trust what works lately**: it tries weighting the most recent training year double and keeps whichever tests better.
  - **Scoreboard**: every source scored on its own on the test year.
  - **"🌤️ Predicted storm isn't here"** taps (shown while an alert is up): quiet periods someone confirmed weigh
    3x in training.

## Known limits and guesses

- All thresholds in `stormwatch/config.py` are first guesses until we replay past storms.
- ECMWF ensemble data is 3-hourly, so its hourly rain is spread out and may fall below the 1 mm rule.
- Storm motion uses two snapshots only. Storms more than about 300 km away often weaken before arriving.
- CallMeBot is free but unofficial, with no delivery guarantee. Meta's official WhatsApp API (about US$0.011 per alert
  in Uruguay) can replace it later by changing `stormwatch/notify.py`.
- GitHub can run scheduled jobs a few minutes late, and pauses them in public repositories after 60 days without
  activity (it emails first; one click turns them back on).

Data: NOAA CPC, NOAA GOES-19 GLM (AWS Open Data), Open-Meteo (CC BY 4.0, non-commercial free tier).


## Letting other people sign up for alerts (free)

The sign-up service in `signup/` runs on Cloudflare Workers (free plan). Once it's live, anyone who opens
the app and taps **Enable storm alerts** is signed up: no codes to copy. The storm check sends each alert
to your own phones (PUSH_SUBSCRIPTIONS) plus everyone signed up, and forgets phones that turned alerts off.
Test alerts only go to your own phones.

One-time setup:
1. Create a free account at dash.cloudflare.com and open **Workers & Pages** once, so it picks your
   `workers.dev` subdomain.
2. Create an API token: My Profile → API Tokens → Create Token → template **Edit Cloudflare Workers**.
3. Add two repository secrets: `CLOUDFLARE_API_TOKEN` (the token) and `CLOUDFLARE_ACCOUNT_ID`
   (shown on the Workers & Pages overview).
4. Run the **Sign-up service** workflow, then the **Web page** workflow (Actions tab → Run workflow).

The service only accepts sign-ups from the Stormwatch page, only real push addresses (Apple, Google,
Mozilla, Microsoft), and at most 1000 phones. For storm alerts it stores nothing but each phone's push address.

## Pet care (medication, food, baths)

The app's second tab, for any owner: add each medication (dose, times a day, box or bottle size, how much is left), food
(grams a day, bag size) and baths (every how many days). The app works out when each one runs out and sends a phone
reminder some days before (7 unless changed), another 2 days before, and one on the day a bath is due, all at 9:00 in
the time zone of the phone that last changed the list. It counts what should have been used, not what was really
given, so correct the number with **Edit** when it drifts.

- **Sharing:** "Share with family" gives a private link. Everyone with it sees and edits the same list and gets the
  reminders. Newest edit wins, item by item, and it works offline. The link is also the only way to recover the list.
- **Privacy:** the list and the reminder texts are encrypted on the phone (AES-GCM). The key is made from the code after
  `#family=` in the link, which browsers never send. The sign-up service keeps the scrambled text, the reminder times
  and the family's push addresses. Nothing about pets goes in this repository, its logs or `status.json`.
- **Sending:** the 5-minute check asks the service which reminders are due and passes the scrambled text on
  (`stormwatch/care.py`); the phone opens it (`site/sw.js`).
- **Code:** sums and encryption in `site/care-core.js`, the card in `site/care.js`, storage in `signup/worker.js`.
  Tests: `node --test tests/care.test.mjs`.
