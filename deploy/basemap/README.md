# Offline basemap

The dashboard draws a Protomaps vector basemap of the area of operations from one PMTiles file stored on the Pi (decision 0019, plan P6).
The leader's laptop never needs an internet connection to show the map.

## Source and license

The basemap comes from the Protomaps daily build of OpenStreetMap data at `https://build.protomaps.com/<YYYYMMDD>.pmtiles`.
The data is published under the Open Database License (ODbL), which allows download and reuse with attribution.
The map must show the attribution `© OpenStreetMap contributors, Protomaps`, which the dashboard passes to `protomaps-leaflet`.
Bulk downloading from `tile.openstreetmap.org` is forbidden by its tile usage policy, so that source is never used.

## Preparing an extract

Run these steps on a machine with internet access before the deployment.
Install the `pmtiles` command-line tool first, for example with `brew install pmtiles` or from the `go-pmtiles` release page.

```sh
pmtiles extract https://build.protomaps.com/<YYYYMMDD>.pmtiles aoo.pmtiles \
  --bbox=<min_lon>,<min_lat>,<max_lon>,<max_lat> --maxzoom=15
pmtiles verify aoo.pmtiles
pmtiles show aoo.pmtiles
scp aoo.pmtiles fireteam-pi:/var/lib/fireteam-link/tiles/basemap.pmtiles
```

- Zoom 15 shows streets, paths, and buildings, and Leaflet over-zooms the vector data to zoom 18 without blurring.
- The extract is one file, so copying, checking, and replacing it is simple.
- Record the bounding box, the build date, and the file size in the gate report for each field session.
- Only the files under `/var/lib/fireteam-link/tiles/` are served, and the dashboard reads `basemap.pmtiles`.

## Serving

The api service serves the file at `/api/v1/tiles/basemap.pmtiles` with Starlette's `FileResponse`, which answers HTTP range requests with `206 Partial Content` since Starlette 0.39.
The browser reads only the byte ranges it needs, so no tile server process is needed.
A range outside the file gets `416`, and the route requires the operator session like every other data route.
The route is part of [`protocol/api/openapi.yaml`](../../protocol/api/openapi.yaml).

## Bench sample

The field location is undetermined, so development and bench tests use a small placeholder extract until the team picks its bench area.
The sample is committed as [`sample/sample.pmtiles`](sample/sample.pmtiles).

| Item | Value |
| --- | --- |
| Area | A few blocks of Central Park, New York, around the Great Lawn |
| Bounding box | `-73.9680,40.7790,-73.9630,40.7830` |
| Zoom levels | 13 to 15 (6 tiles) |
| Protomaps build | `20261118` |
| Size | 371,085 bytes |

The sample was created with this command.

```sh
pmtiles extract https://build.protomaps.com/20261118.pmtiles sample.pmtiles \
  --bbox=-73.9680,40.7790,-73.9630,40.7830 --minzoom=13 --maxzoom=15
pmtiles verify sample.pmtiles
```

The `--minzoom=13` option keeps the sample small by leaving out the large low-zoom world tiles.
A field extract keeps every zoom level from 0, so the map still shows context when zoomed out.

## Offline check

`npm run check:basemap` in `dashboard/` proves that the sample loads in a real browser with networking disabled.
It builds a page from [`dashboard/checks/basemap/`](../../dashboard/checks/basemap/) with Leaflet and `protomaps-leaflet`, and serves it together with the sample through a small Starlette server that uses `FileResponse`, as the Pi does.
Playwright opens the page in Chromium and aborts every request that does not go to `127.0.0.1` or `localhost`.
The check passes only if no outside request was attempted, every archive request was answered with `206`, and the map tiles were drawn with real map content.
The one-time setup is `npx playwright install chromium`, and the server needs the `commandpost` environment from `uv sync`.
