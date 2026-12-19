import {defineConfig} from '@playwright/test'
export default defineConfig({
  use:{channel:'chrome',baseURL:'http://127.0.0.1:5193'},
  webServer:{command:'pnpm dev --host 127.0.0.1 --port 5193 --strictPort',url:'http://127.0.0.1:5193'}
})
