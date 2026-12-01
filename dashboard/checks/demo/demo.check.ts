import { expect, test } from '@playwright/test'
import { readFile } from 'node:fs/promises'

test('production dashboard runs offline through the real stack and recovers from API restart', async ({
  page,
  context,
}, info) => {
  const external: string[] = []
  const errors: string[] = []
  const tiles: number[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    // Chromium reports expected login challenges and local resource interruptions as network errors.
    if (message.type() === 'error' && message.location().url === '') errors.push(message.text())
  })
  page.on('response', (response) => {
    if (response.url().endsWith('/api/v1/tiles/basemap.pmtiles')) tiles.push(response.status())
  })
  await context.route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (url.hostname === '127.0.0.1' || url.protocol === 'data:' || url.protocol === 'blob:')
      await route.continue()
    else {
      external.push(url.href)
      await route.abort('internetdisconnected')
    }
  })
  await page.goto('/')
  await page.getByLabel('Operator passphrase').fill('local-course-demo')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Live', { exact: true })).toBeVisible()
  await expect(page.locator('.tracker')).toHaveCount(3)
  await expect(page.getByText('SOS', { exact: true })).toBeVisible()
  await expect(page.getByText('Man-down', { exact: true })).toBeVisible()
  await expect(page.locator('.leaflet-tooltip')).toHaveCount(3)
  await expect(
    page.locator('.leaflet-overlay-pane polyline, .leaflet-overlay-pane path'),
  ).toHaveCount(6)
  await expect.poll(() => tiles.length).toBeGreaterThan(0)
  expect(tiles.every((status) => status === 206)).toBe(true)
  for (const [width, height] of [
    [1366, 768],
    [1024, 768],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width, height })
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width)
    expect(
      await page
        .getByRole('button', { name: 'New geofence' })
        .evaluate((el) => el.getBoundingClientRect().height),
    ).toBeGreaterThanOrEqual(44)
    await page.screenshot({ path: info.outputPath(`dashboard-${width}.png`), fullPage: true })
  }
  await page.setViewportSize({ width: 1366, height: 768 })
  const map = page.getByLabel('Tracker map', { exact: true })
  await page.getByRole('button', { name: 'New geofence' }).click()
  await page.getByLabel('Name', { exact: true }).fill('Bench zone')
  await page.getByRole('button', { name: 'Save geofence' }).click()
  await expect(page.getByRole('alert')).toHaveText('Add at least three map points.')
  for (const [x, y] of [
    [175, 100],
    [280, 100],
    [280, 190],
    [175, 190],
  ] as const)
    await map.click({ position: { x, y } })
  await page.getByRole('button', { name: 'Save geofence' }).click()
  await expect(page.getByText('Bench zone', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Edit' }).click()
  await page.getByLabel('Name', { exact: true }).fill('Updated zone')
  await page.getByRole('button', { name: 'Save geofence' }).click()
  await expect(page.getByText('Updated zone', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByText('No saved geofences.')).toBeVisible()
  await page.getByRole('checkbox', { name: 'Tracker 3' }).check()
  await page.getByLabel('Message', { exact: true }).fill('Classroom check in')
  await page.getByRole('button', { name: 'Send message' }).click()
  await expect(page.getByText('Tracker 3 · Acknowledged (1)', { exact: true })).toBeVisible()
  const snapshot = await (await context.request.get('/api/v1/snapshot')).json()
  expect(Object.values(snapshot.trails).map((trail) => (trail as unknown[]).length)).toEqual([
    4, 4, 4,
  ])
  const browserTimeOrigin = await page.evaluate(() => performance.timeOrigin)
  const pidFile = process.env.FL_DEMO_API_PID
  if (!pidFile) throw new Error('missing demo API PID file')
  const old = Number(await readFile(pidFile, 'utf8'))
  process.kill(old, 'SIGTERM')
  await expect.poll(async () => Number(await readFile(pidFile, 'utf8'))).not.toBe(old)
  await expect(page.getByText('Live', { exact: true })).toBeVisible({ timeout: 20000 })
  await expect(page.getByText('Tracker 3 · Acknowledged (1)', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => performance.timeOrigin)).toBe(browserTimeOrigin)
  expect(errors).toEqual([])
  expect(external).toEqual([])
})
