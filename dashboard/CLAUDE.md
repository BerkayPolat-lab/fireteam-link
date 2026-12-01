# Dashboard

Operator UI for Fireteam Link: React, TypeScript, and Vite.
The map uses Leaflet, local PMTiles, and click-to-place geofence corners.

## Build, run, and test

Node 24 LTS (pinned in `.nvmrc`; run `nvm use` in this folder), npm with a committed `package-lock.json`.
Run every command from `dashboard/`.
CI runs the same checks in the `dashboard` job of `.github/workflows/ci.yml`.

| Task                              | Command                                               |
| --------------------------------- | ----------------------------------------------------- |
| Install exactly from the lockfile | `npm ci`                                              |
| Dev server with hot reload        | `npm run dev`                                         |
| Lint (oxlint, warnings fail)      | `npm run lint`                                        |
| Format                            | `npm run format` (check only: `npm run format:check`) |
| Type check                        | `npm run typecheck`                                   |
| Test                              | `npm test` (watch mode: `npm run test:watch`)         |
| Test with coverage                | `npm run test:coverage`                               |
| Production build to `dist/`       | `npm run build`                                       |
| Preview the production build      | `npm run preview`                                     |
| Offline basemap check (Phase 1)   | `npm run check:basemap`                               |

- Tests use Vitest with jsdom and Testing Library; put them next to the code as `*.test.tsx`.
- Add dependencies with `npm install <pkg>` or `npm install -D <pkg>` and commit `package-lock.json`.
- `npm run check:basemap` loads the sample basemap in Chromium with every outside request blocked (see `deploy/basemap/README.md`).
  One-time setup: `npx playwright install chromium`; the test server also needs `uv sync` in `commandpost/`.
- Prettier owns formatting (no semicolons, single quotes, 100 columns); do not hand-format.

- Run `npm run check:demo` to build the production app and test it in Chromium against the real API, broker, state, outbox and fake gateway.
  Install Mosquitto, uv and Chromium first.
  The test blocks external requests, takes laptop and narrow-screen screenshots, and restarts the API.
- Use [the indoor replay instructions](../tools/gnss-replay/README.md) to open an interactive demo.
- The deployed site and API share an origin. Vite's production build is served by `fireteam_link.api --dashboard <dist-directory>`.
