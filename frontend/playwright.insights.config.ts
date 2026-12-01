import {defineConfig, devices} from "@playwright/test";

// Browser interaction and HTTP contract fixtures only: no operating backend,
// reviews, credentials, paid provider, or GPU are used by this suite.
export default defineConfig({
  testDir:"./e2e", testMatch:"review-insights.spec.ts",
  outputDir:"test-results/review-insights-v2", workers:1, fullyParallel:false,
  forbidOnly:true, retries:0, timeout:30000,
  reporter:[["list"],["json",{outputFile:"test-results/review-insights-v2-results.json"}]],
  use:{baseURL:"http://127.0.0.1:4179", screenshot:"only-on-failure", trace:"retain-on-failure",
    launchOptions:process.env.YOUTOPIA_TEST_CHROME_PATH?{executablePath:process.env.YOUTOPIA_TEST_CHROME_PATH}:{}},
  webServer:{command:"./node_modules/.bin/vite --host 127.0.0.1 --strictPort --port 4179",
    url:"http://127.0.0.1:4179",reuseExistingServer:false,env:{VITE_PRODUCT_EVENTS_ENABLED:"false"}},
  projects:[
    {name:"insights-desktop",use:{...devices["Desktop Chrome"],viewport:{width:1280,height:900},colorScheme:"light"}},
    {name:"insights-mobile",use:{...devices["Desktop Chrome"],viewport:{width:390,height:844},colorScheme:"light"}},
  ],
});
