import { defineConfig } from '@playwright/test'

/**
 * 前端 E2E 配置：自动拉起 dev server（端口 5173），
 * 用例通过 page.route 拦截全部 /api/v1/** 脱机运行，不依赖真实后端/AI。
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 30000,
  expect: { timeout: 10000 },
  fullyParallel: false,
  retries: 0,
  use: {
    // 使用本地 Mac 上安装的 Google Chrome，避免下载 Chromium
    channel: 'chrome',
    baseURL: 'http://localhost:5173',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:5173',
    reuseExistingServer: !process.env.CI,
    timeout: 120000,
  },
})
