import { defineConfig, devices } from '@playwright/test'

const PORT = 4179

// Offline basemap check (plan P6). One-time setup: npx playwright install chromium
export default defineConfig({
  testDir: '.',
  testMatch: 'basemap.check.ts',
  fullyParallel: false,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `uv run --project ../commandpost python checks/basemap/serve.py ${PORT}`,
    url: `http://127.0.0.1:${PORT}/`,
    cwd: '../..',
    reuseExistingServer: false,
    timeout: 60_000,
  },
})
