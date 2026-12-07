import { defineConfig, devices } from "@playwright/test";

// Opt-in real Spring + owned synthetic PostgreSQL/Redis. Never a remote base URL.
if (process.env.YOUTOPIA_REAL_ADMIN_SECURITY_E2E !== "true")
  throw new Error("Use the owned loopback admin-security browser harness");
function testPort(name: string) {
  const value = process.env[name] ?? "";
  if (!/^[0-9]{4,5}$/.test(value) || Number(value) < 1024 || Number(value) > 65535)
    throw new Error("An explicit isolated loopback test port is required");
  return value;
}
const webPort = testPort("YOUTOPIA_TEST_WEB_PORT");
const apiPort = testPort("YOUTOPIA_TEST_HTTP_PORT");
if (webPort === apiPort) throw new Error("Browser and API test ports must differ");

export default defineConfig({
  testDir: "./e2e",
  testMatch: "admin-security.spec.ts",
  outputDir: "test-results/admin-security-real",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 90_000,
  reporter: [["list"], ["json", { outputFile: "test-results/admin-security-real-results.json" }]],
  use: {
    baseURL: "http://127.0.0.1:" + webPort,
    serviceWorkers: "block",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    video: "off",
    launchOptions: process.env.YOUTOPIA_TEST_CHROME_PATH
      ? { executablePath: process.env.YOUTOPIA_TEST_CHROME_PATH }
      : {},
  },
  webServer: {
    command: "./node_modules/.bin/vite --host 127.0.0.1 --strictPort --port " + webPort,
    url: "http://127.0.0.1:" + webPort,
    reuseExistingServer: false,
    env: { VITE_PRODUCT_EVENTS_ENABLED: "false", YOUTOPIA_TEST_HTTP_PORT: apiPort },
  },
  projects: [{
    name: "admin-security-real",
    use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 }, colorScheme: "light" },
  }],
});
