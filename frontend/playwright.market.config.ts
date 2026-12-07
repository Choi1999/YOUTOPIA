import { defineConfig, devices } from "@playwright/test";

// Built UI and synthetic loopback contracts only. External requests are blocked
// by this suite's fixtures; no production data or paid provider is contacted.
export default defineConfig({
  testDir: "./e2e",
  testMatch: "market-insights.spec.ts",
  outputDir: "test-results/market",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 30_000,
  reporter: [["list"], ["json", { outputFile: "test-results/market-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:4199",
    serviceWorkers: "block",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH
      ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH }
      : {},
  },
  webServer: {
    command: "node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --strictPort --port 4199",
    url: "http://127.0.0.1:4199",
    reuseExistingServer: false,
  },
  projects: [
    { name: "market-desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "light" } },
    { name: "market-mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, colorScheme: "light" } },
  ],
});
