import { defineConfig, devices } from "@playwright/test";
const webPort = process.env.YOUTOPIA_TEST_WEB_PORT ?? "4173";
if (!/^[0-9]{4,5}$/.test(webPort) || Number(webPort) < 1024 || Number(webPort) > 65535)
  throw new Error("A loopback browser-test port is required");
export default defineConfig({
  testDir: "./e2e",
  outputDir: "test-results/service",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  reporter: [
    ["list"],
    ["json", { outputFile: "test-results/service-results.json" }],
  ],
  timeout: 45000,
  use: {
    baseURL: "http://127.0.0.1:" + webPort,
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH
      ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH }
      : {},
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    video: "off",
  },
  webServer: {
    command: "./node_modules/.bin/vite --host 127.0.0.1 --strictPort --port " + webPort,
    url: "http://127.0.0.1:" + webPort,
    reuseExistingServer: false,
  },
  projects: [
    {
      name: "connected-sources-real",
      testMatch: "connected-sources.spec.ts",
      use: { ...devices["Desktop Chrome"], viewport: {width:1280,height:900}, colorScheme:"light" },
    },
    {
      name: "market-insights-real",
      testMatch: "market-insights-real.spec.ts",
      use: { ...devices["Desktop Chrome"], viewport: {width:1280,height:900}, colorScheme:"light" },
    },
    {
      name: "review-insights-real",
      testMatch: "review-insights-real.spec.ts",
      use: { ...devices["Desktop Chrome"], viewport: {width:1280,height:900}, colorScheme:"light" },
    },
    {
      name: "db-publications",
      testMatch: "publications-db.spec.ts",
      use: { ...devices["Desktop Chrome"] },
    },
    {
      name: "real-service",
      testMatch: "service.spec.ts",
      grep: /real isolated Spring\/PostgreSQL\/Redis browser flow/,
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 900 },
        colorScheme: "dark",
      },
    },
    { name: "service-panels", testMatch: "service.spec.ts", grepInvert: /real isolated Spring\/PostgreSQL\/Redis browser flow/, use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "dark" } },
    { name: "collection-filters", testMatch: "game-filters.spec.ts", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, colorScheme: "dark" } },
    ...(["dark", "light"] as const).flatMap((colorScheme) => [
      {
        name: "visual-desktop-" + colorScheme,
        testMatch: "service.visual.spec.ts",
        use: {
          ...devices["Desktop Chrome"],
          viewport: { width: 1280, height: 900 },
          colorScheme,
        },
      },
      {
        name: "visual-mobile-" + colorScheme,
        testMatch: "service.visual.spec.ts",
        use: {
          ...devices["Desktop Chrome"],
          viewport: { width: 390, height: 844 },
          colorScheme,
        },
      },
    ]),
  ],
});
