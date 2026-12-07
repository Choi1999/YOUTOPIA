import { defineConfig, devices } from "@playwright/test";

// Built SPA + synthetic loopback HTTP only. No production data or paid provider.
export default defineConfig({
  testDir: "./e2e",
  testMatch: "navigation.spec.ts",
  outputDir: "test-results/navigation",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 30_000,
  reporter: [["list"], ["json", { outputFile: "test-results/navigation-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:4197",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    serviceWorkers: "block",
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH
      ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH }
      : {},
  },
  webServer: {
    command: "node_modules/.bin/vite preview --host 127.0.0.1 --strictPort --port 4197",
    url: "http://127.0.0.1:4197",
    reuseExistingServer: false,
  },
  projects: [
    { name: "navigation-desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "light" } },
    { name: "navigation-mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, colorScheme: "light" } },
  ],
});
