import { defineConfig, devices } from "@playwright/test";

// Built UI + synthetic HTTP responses on loopback only. This suite does not
// establish a running production backend, database, collector or paid provider.
export default defineConfig({
  testDir: "./e2e",
  testMatch: "empty-data.spec.ts",
  outputDir: "test-results/empty-data",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 30_000,
  reporter: [["list"], ["json", { outputFile: "test-results/empty-data-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:4194",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH
      ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH }
      : {},
  },
  webServer: {
    command: "node_modules/.bin/vite preview --host 127.0.0.1 --strictPort --port 4194",
    url: "http://127.0.0.1:4194",
    reuseExistingServer: false,
  },
  projects: [
    { name: "empty-desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "light" } },
    { name: "empty-mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, colorScheme: "light" } },
  ],
});
