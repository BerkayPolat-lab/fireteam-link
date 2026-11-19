import { expect, test } from '@playwright/test'

const LOCAL_HOSTS = new Set(['127.0.0.1', 'localhost'])

test('sample basemap renders with every outside request blocked', async ({ page, context }) => {
  const blocked: string[] = []
  await context.route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (url.protocol === 'data:' || url.protocol === 'blob:' || LOCAL_HOSTS.has(url.hostname)) {
      await route.continue()
    } else {
      blocked.push(url.href)
      await route.abort('internetdisconnected')
    }
  })

  const tileStatuses: number[] = []
  page.on('response', (response) => {
    if (response.url().endsWith('/api/v1/tiles/basemap.pmtiles')) {
      tileStatuses.push(response.status())
    }
  })

  await page.goto('/')

  // Without tile data every canvas is one flat background color, so count distinct colors.
  await expect
    .poll(
      () =>
        page.evaluate(() => {
          const colors = new Set<number>()
          for (const canvas of document.querySelectorAll<HTMLCanvasElement>(
            '.leaflet-tile-pane canvas',
          )) {
            const ctx = canvas.getContext('2d')
            if (ctx === null || canvas.width === 0) continue
            const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height)
            for (let i = 0; i < data.length; i += 4) {
              colors.add(((data[i] ?? 0) << 16) | ((data[i + 1] ?? 0) << 8) | (data[i + 2] ?? 0))
            }
          }
          return colors.size
        }),
      { timeout: 20_000 },
    )
    .toBeGreaterThan(500)

  expect(tileStatuses.length).toBeGreaterThan(0)
  expect(tileStatuses.every((status) => status === 206)).toBe(true)
  expect(blocked).toEqual([])
})
