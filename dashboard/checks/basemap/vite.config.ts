import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

// Builds the offline basemap check page into checks/basemap/dist.
export default defineConfig({
  root: fileURLToPath(new URL('.', import.meta.url)),
  base: './',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
