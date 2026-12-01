import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 2,
  timeout: 60_000,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: { trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
    { name: 'firefox', use: { browserName: 'firefox' } },
    { name: 'webkit', use: { browserName: 'webkit' } },
  ],
  webServer: [
    // Both test modes intentionally run from this project, on distinct ports.
    { command: 'npm run dev:demo -- --host 127.0.0.1 --port 4173 --strictPort --bypass-lock', url: 'http://127.0.0.1:4173', env: { VITE_STATIC_DATA: 'true' }, reuseExistingServer: !process.env.CI },
    { command: 'npm run dev -- --host 127.0.0.1 --port 4174 --strictPort --bypass-lock', url: 'http://127.0.0.1:4174', env: { VITE_STATIC_DATA: 'false' }, reuseExistingServer: !process.env.CI },
  ],
})
