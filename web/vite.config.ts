import { defineConfig, loadEnv } from 'vite'
import { install } from './mock/effectiveness.mjs'

export default defineConfig(({ mode }) => ({
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  plugins:
    loadEnv(mode, process.cwd()).VITE_USE_EFFECTIVENESS_API === 'true'
      ? []
      : [
          {
            name: 'effectiveness-demo',
            configureServer: install,
            configurePreviewServer: install,
          },
        ],
}))
