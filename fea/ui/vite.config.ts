import { svelte } from '@sveltejs/vite-plugin-svelte'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'
import path from 'node:path'

// The built bundle is served by tfea/server.py from tfea/web/ (no Node needed at run time).
export default defineConfig({
  base: './',
  plugins: [tailwindcss(), svelte()],
  resolve: { alias: { $lib: path.resolve(import.meta.dirname, 'src/lib') } },
  build: { outDir: '../tfea/web', emptyOutDir: true, chunkSizeWarningLimit: 1200 },
  server: { proxy: { '/api': `http://127.0.0.1:${process.env.TFEA_PORT || 8770}` } },
})
