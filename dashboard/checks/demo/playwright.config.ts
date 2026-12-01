import { defineConfig } from '@playwright/test'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const port = 4181
const pidFile =
  process.env.FL_DEMO_API_PID ?? join(tmpdir(), 'fireteam-link-demo-api-' + process.pid)
process.env.FL_DEMO_API_PID = pidFile
export default defineConfig({
  testDir: '.',
  testMatch: 'demo.check.ts',
  reporter: 'list',
  workers: 1,
  timeout: 60_000,
  use: { baseURL: `http://127.0.0.1:${port}`, viewport: { width: 1366, height: 768 } },
  webServer: {
    command: `uv run --project ../commandpost python ../tools/gnss-replay/run.py --port ${port} --rebase --offset-trackers --demo-alerts --api-pid "${pidFile}"`,
    url: `http://127.0.0.1:${port}/api/v1/health`,
    cwd: '../..',
    timeout: 60_000,
  },
})
