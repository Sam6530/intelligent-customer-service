import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  return {
    plugins: [vue()],
    server: { host: '0.0.0.0', proxy: { '/api': { target: env.BACKEND_URL || 'http://127.0.0.1:8000', changeOrigin: false } } },
    build: { rollupOptions: { output: { manualChunks: { 'element-plus': ['element-plus'], 'schema': ['zod'] } } } },
  }
})
