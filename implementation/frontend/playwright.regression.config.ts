import { defineConfig } from '@playwright/test'
const live = process.env.ICS_LIVE === '1'
export default defineConfig({
  testMatch: live ? '**/live.spec.ts' : '**/{flows,memory}.spec.ts',
  testDir: './tests/e2e', fullyParallel: false, timeout: 35000, workers: 1,
  use: { channel: process.env.PLAYWRIGHT_CHANNEL || 'chrome', baseURL: 'http://127.0.0.1:5178', viewport: { width: 1440, height: 1000 }, trace: live ? 'off' : 'retain-on-failure' },
  webServer: { command: `node node_modules/vite/bin/vite.js ${live ? '' : '--mode demo'} --host 127.0.0.1 --port 5178 --strictPort`, url: 'http://127.0.0.1:5178', reuseExistingServer: !live && !process.env.CI },
})
