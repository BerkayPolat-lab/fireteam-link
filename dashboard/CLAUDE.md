# Dashboard

Operator UI for Fireteam Link: React, TypeScript, and Vite.
Leaflet and Leaflet.draw are added with the map milestones in Phase 9 of `docs/plan.md`.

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
