import { defineConfig, devices } from "@playwright/test";

// Real built UI with synthetic loopback HTTP contracts only. No production DB,
// collector, classification model, source review or paid provider is involved.
export default defineConfig({
  testDir: "./e2e",
  testMatch: "review-activity.spec.ts",
  outputDir: "test-results/review-activity",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 30_000,
  reporter: [["list"], ["json", { outputFile: "test-results/review-activity-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:4196",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH
      ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH }
      : {},
  },
  webServer: {
    command: "node_modules/.bin/vite preview --host 127.0.0.1 --strictPort --port 4196",
    url: "http://127.0.0.1:4196",
    reuseExistingServer: false,
  },
  projects: [
    { name: "activity-desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "light" } },
    { name: "activity-mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, colorScheme: "light" } },
  ],
});
