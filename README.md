# TheWalk Text

A text-first, no-hardware edition inspired by [Roni Bandini's TheWalk](https://github.com/ronibandini/TheWalk). It keeps the virtual journey and real pedestrian routing, but replaces the Raspberry Pi/servo installation with browser dashboards.

## Shared daily text dashboard

Run the shared Buenos Aires virtual walker with:

```bash
python3 daily_app.py
```

Open <http://127.0.0.1:8766>. The first visitor on each Buenos Aires calendar day generates a random-bearing destination, snapped to and verified against a pedestrian route. When that route is finished, the walker archives the leg and starts the next random destination from the arrival point, so the ride continues through the day with the same rest cadence; the next Buenos Aires day starts from the last position. All visitors share the same position, route history, journal, and settings. Defaults are **90 seconds per 100 m**, **120 minutes walking**, then a **30-minute rest**; the dashboard uses those fixed values and no longer exposes settings controls. The ASCII dashboard shows current position, all routes, distance/time statistics, the journal, and an About section.

Rest-stop journal entries use nearby OpenStreetMap labels and route instructions. They are map-derived notes, not camera observations or proof that a person would see a particular feature. OSRM/Overpass are public best-effort services; a free host without scheduled tasks generates the day's first leg only when first visited that day; later legs chain automatically as each route finishes.

For local WSGI, use `daily_app.application`; it stores state in `data/daily_walk.json`. Vercel uses `wsgi.app` and a private Vercel Blob so shared route history survives serverless invocations; see **Deploy on Vercel** below.

### Deploy on Vercel

The Vercel entry point and Python Blob SDK are configured in `pyproject.toml`; `vercel.json` bundles the dashboard assets. Production storage must be a **private Blob** connected to the project with OIDC (no long-lived storage token is committed):

```bash
npx vercel project create thewalk-text-daily
npx vercel link --yes --project thewalk-text-daily
npx vercel storage create thewalk-daily-state --type blob --access private
npx vercel storage connect thewalk-daily-state --project thewalk-text-daily --environment production --environment preview --yes
npx vercel deploy --prod --yes
```

The Vercel account/token needs permission to create projects and storage in the selected team. Local WSGI continues to use the JSON file; set `THEWALK_STORAGE=file` to force that backend under a local Vercel dev server.

## What it does

- Starts at Plaza de Mayo, Buenos Aires.
- Gets a pedestrian route and turn-by-turn steps to a place name, address, or `latitude,longitude` destination.
- Moves the simulated person along the route at **90 seconds per 100 m** by default (interpreting “1.30 minutes” as 1 minute 30 seconds).
- Shows the live route, current position, distance walked/remaining, walking time, rest time, total elapsed time, progress, next direction, and estimated arrival.
- Supports configurable pace and nightly rest. Defaults: **6 hours**, starting **23:00 Buenos Aires time** (23:00–05:00).
- Saves the current settings and trip locally so they survive a restart.

The original local trip dashboard has no journal or weather feed. Neither dashboard performs physical movement or uses Raspberry Pi, GPIO, servos, an on-device camera, or a printer. Checkpoint visuals, when generated, are browser-rendered street maps rather than camera photos.

## Run locally

The dashboard requires Python 3.9+ and no third-party packages. The accelerated report generator uses Pillow for its route-overview PNG; checkpoint map pages load MapLibre from a CDN and OpenFreeMap tiles, so they need internet access.

```bash
cd /home/rad/projects/thewalk-text
python3 app.py
```

Open <http://127.0.0.1:8765>. Enter a destination, choose **Get walking route**, adjust settings if desired, then **Start virtual walk**. The form is prefilled with `Obelisco, Buenos Aires, Argentina` as a convenient test destination. You can also use coordinates such as `-34.6037,-58.3816`.

The server binds to `127.0.0.1` by default. To choose a different port:

```bash
python3 app.py --port 8766
```

Settings can be changed before a walk starts. An active walk must be reset before making a different route or changing its pace/rest schedule. **Reset** clears the current trip but keeps saved settings.

## Rest and pace model

Pace is continuous along the route: 90 active seconds correspond to 100 m. The rest window is scheduled daily in `America/Argentina/Buenos_Aires`; with the defaults, the simulated person remains stationary from 23:00 until 05:00. Set nightly rest to `0` to disable scheduled rest. Rest duration is configurable from 0 to 12 hours and the start time is configurable in the dashboard.

## Network services

Place-name lookup uses [Nominatim](https://nominatim.org/release-docs/latest/api/Search/); walking directions use the OSRM `foot` profile; the dashboard map uses OpenStreetMap tiles, and the accelerated checkpoint maps use OpenFreeMap vector tiles based on OpenStreetMap data. No API keys are required for these prototype services, but an internet connection is needed for geocoding, routing, and map tiles. Nominatim requests are rate-limited and cached in-process. Public map/routing services are best-effort; for sustained or public deployment, use service providers or self-hosted endpoints appropriate to your traffic.

The map displays OpenStreetMap attribution. Follow the [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/) and [tile usage policy](https://operations.osmfoundation.org/policies/tiles/).

## Local data

- `data/settings.json` stores pace/rest settings.
- `data/trip.json` stores the route, destination, start time, and trip settings.
- `data/daily_walk.json` stores the shared daily dashboard state and route/journal history.

These runtime files are excluded by `.gitignore`. Remove them manually if you want to clear all local state.

## Random waypoints and accelerated week test

`accelerated_week_test.py` can generate an instant synthetic week with one random-bearing checkpoint per simulated day. For each 4–8 km bearing candidate, it snaps to the nearest OSRM foot-network point, rejects snaps over 150 m, and accepts only a foot route with directions/geometry whose endpoint is within 200 m of that point. These checks reduce river/off-network mistakes but are not a water-polygon or sidewalk-legality guarantee.

```bash
python3 accelerated_week_test.py --days 7 --seed 20261216 --output static/week-run
```

The report includes GeoJSON, GPX, CSV, manifest, route overview, and one HTML map page per checkpoint. The generator is accelerated (no seven-day wait); simulated pace and scheduled rest determine displayed arrival times. The checkpoint pages use OpenFreeMap vector street maps with OpenStreetMap attribution, not Google Street View or street-level photos. To bundle browser-captured PNGs after saving them as `checkpoints/day_01.png`, etc., run:

```bash
python3 -c 'from accelerated_week_test import package_week_test; package_week_test("static/week-run")'
```

Use a fresh output directory for each run. Map pages need an internet connection to load their basemap.

## Tests

Run the standard-library test suite:

```bash
python3 -m unittest discover -s tests -v
```

## Hosting and renewal

The shared dashboard runs on a free PythonAnywhere account at <https://thewalk2.pythonanywhere.com>. That free tier expires **26 January 2027**. Reminder: before that date, extend the account (paid renewal or plan change) or migrate the demo to another host, otherwise the site goes offline. Check the account at <https://www.pythonanywhere.com> and act well before the expiry.

## License and attribution

The original TheWalk repository is MIT licensed. This text edition retains the original MIT notice in `LICENSE`; the dashboard implementation is provided under the same license.
