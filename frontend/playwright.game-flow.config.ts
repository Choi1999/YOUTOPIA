import { defineConfig, devices } from "@playwright/test";

// Built UI and synthetic loopback contracts. Never calls production or providers.
export default defineConfig({
  testDir: "./e2e",
  testMatch: "game-flow.spec.ts",
  outputDir: "test-results/game-flow",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 30_000,
  reporter: [["list"], ["json", { outputFile: "test-results/game-flow-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:4198",
    serviceWorkers: "block",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH } : {},
  },
  webServer: {
    command: "node_modules/.bin/vite preview --host 127.0.0.1 --strictPort --port 4198",
    url: "http://127.0.0.1:4198",
    reuseExistingServer: false,
  },
  projects: [
    { name: "game-flow-desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "light" } },
    { name: "game-flow-mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, colorScheme: "light" } },
  ],
});
