# Accelerated TheWalk week test

This is a synthetic software simulation: seven daily random-bearing legs are generated instantly. Each candidate is snapped to the OSRM foot network, then accepted only if a pedestrian route with directions and geometry reaches the snapped checkpoint.

Checkpoint pages use the OpenFreeMap Liberty vector street map, with OpenStreetMap attribution. The PNG captures are map views, not Google Street View. Three nearby KartaView street photos are included with photo IDs, capture dates, attribution, and AI-generated visual notes in `final_journal.md`; their 2018/2021 capture dates are not current-condition evidence.

The journal also records map-only descriptions for the four checkpoints without nearby street imagery, route bearings, route distances, snap offsets, simulation timestamps, imagery attribution, and limitations. The ZIP includes the journal, photos, and route artifacts.

Snapping and routing cannot prove every path is legally walkable or exclude all bridge/water-adjacent segments. See `manifest.json` for each snap offset and route verification result.
