# 0019: Offline basemap

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 9 (P6)](../phase1-pi-browser-plan.md#9-p6-offline-basemap)
- **Answers:** "offline basemap assets"

## Context

The dashboard shows trackers, trails, and geofences on a map with Leaflet and Leaflet.draw, as the proposal specifies, but the field has no internet.
Bulk downloading from `tile.openstreetmap.org` is forbidden by its tile usage policy, and the field location is not yet known.

## Decision

The procedure is [`deploy/basemap/README.md`](../../deploy/basemap/README.md).

- **Source**: a Protomaps daily build of OpenStreetMap data, published for download and reuse under the ODbL with attribution.
- **Preparation** on a machine with internet, before deployment: `pmtiles extract` cuts the area of operations to one PMTiles file with `--maxzoom=15`, `pmtiles verify` checks it, and it is copied to `/var/lib/fireteam-link/tiles/basemap.pmtiles` on the Pi.
- Zoom 15 shows streets, paths, and buildings; Leaflet over-zooms the vector data to zoom 18 without blurring.
- The bounding box and build date are recorded in the gate report for each field session.
- **Serving**: the API serves the file at `GET /api/v1/tiles/basemap.pmtiles` with HTTP range requests through Starlette's `FileResponse` ([0016](0016-http-and-live-sync.md)); no tile server process is needed.
- **Drawing**: `protomaps-leaflet` renders the vector tiles inside Leaflet, with `light` and `dark` styles following the dashboard theme and the OpenStreetMap and Protomaps attribution.
- The map shows the outline of the extract and warns when a tracker reports a position outside it.
- Until the field location is chosen, development and bench tests use the committed sample [`deploy/basemap/sample/sample.pmtiles`](../../deploy/basemap/sample/sample.pmtiles).
- Satellite or aerial imagery is not part of Phase 1; it could be added later as a second, raster PMTiles file if a suitably licensed source covers the area.

## Alternatives considered

| Aspect | Vector PMTiles through protomaps-leaflet (chosen) | Pre-rendered raster tiles |
| --- | --- | --- |
| Legal offline source | Protomaps builds, ODbL | Render your own, or find a provider allowing bulk download |
| Size for a typical area | Small | Several times larger |
| Light and dark themes | Restyled in the browser | Two tile sets |
| Rendering cost on the laptop | Higher, in a canvas | Lowest |
| Fits Leaflet | Through a plugin | Natively |

## Consequences

- One file per area is simple to copy, check, and replace, and the SD card holds no tile tree.
- The dashboard needs canvas rendering on the leader's laptop, which a recent browser handles.
- Each field session needs a fresh extract prepared with internet beforehand.

## Departures

- The plan called for a test extract of the bench area, but no bench area is chosen yet, so the committed sample is a placeholder extract of a few blocks around the Great Lawn in Central Park, New York (Protomaps build `20261118`, 371,085 bytes).
- The sample is cut with `--minzoom=13` to stay under 1 MB; a field extract keeps every zoom level from 0.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_retention_estimate.py::test_basemap_sample_is_recorded`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_tiles_route_supports_ranges`
- CI: the Command post job runs `uv run pytest --cov`, which includes the tests above.
- Phase 1 and CI: `npm run check:basemap` in `dashboard/` (the Offline basemap job) renders the sample extract in Chromium with every outside request blocked and requires HTTP range responses.
- Phase 9 bench: a browser test with the external network blocked shows the map and makes no outside request.
- Phase 12 bench: the field extract covers the area of operations, and its bounding box and build date are in the gate report.
