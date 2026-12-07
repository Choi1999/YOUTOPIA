import { expect, test, type Page } from "@playwright/test";

// Deliberately synthetic API contracts. The built browser UI is real, but no
// production service/DB, private review, collector, model or paid API is used.
const asOf = "2026-12-01T00:00:00Z";
const member = { kind: "USER", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1" };
const zeroMetric = { availability: "AVAILABLE", value: 0, observedAt: asOf };
const game = {
  gameId: "steam:570", steamAppId: 570, name: "Synthetic Zero Observation",
  developers: { availability: "UNAVAILABLE", value: null },
  releaseAt: { availability: "UNAVAILABLE", value: null },
  steamConnection: "CONNECTED", youtubeConnection: "PENDING_CONTRACT",
  currentCcu: zeroMetric, peak24h: zeroMetric,
  newYoutubeVideos: { availability: "PENDING_CONTRACT", value: null, observedAt: null },
  reviewAvailability: "UNAVAILABLE", analysisAvailability: "UNAVAILABLE", gameEventAvailability: "UNAVAILABLE",
  freshness: "UNASSESSED", evidence: { steam: "IN_PERIOD", youtube: "PENDING_CONTRACT", completeness: "PARTIAL", days: 30, group: 2, latestDataAt: asOf },
};
type FixtureOptions = { gamesFailure?: boolean; reviewState?: "NO_DATA" | "NOT_CONFIGURED"; marketState?: "EMPTY" | "NOT_CONFIGURED" };

async function contracts(page: Page, options: FixtureOptions = {}) {
  const calls: { path: string; method: string; query: URLSearchParams }[] = [];
  const unknown: string[] = [], outside: string[] = [], pageErrors: string[] = [], consoleErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  page.on("console", message => {
    // A deliberate HTTP 503 may emit Chromium's network diagnostic. It remains
    // visible as an application alert; only unrelated JS/React errors fail here.
    if (message.type() === "error" && !/^Failed to load resource:.*status of 503/.test(message.text()))
      consoleErrors.push(message.text());
  });
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === "http://127.0.0.1:4194") return route.continue();
    // The existing application imports this public font stylesheet. Supply a
    // local empty stylesheet instead of contacting Google or changing the app.
    // Every other external destination/resource remains blocked and fails below.
    if (url.protocol === "https:" && url.hostname === "fonts.googleapis.com"
        && request.resourceType() === "stylesheet")
      return route.fulfill({ status: 200, contentType: "text/css", body: "/* Synthetic font stylesheet: no external request. */" });
    outside.push(url.origin); return route.abort();
  });
  await page.route("**/api/v1/**", async route => {
    const req = route.request(), url = new URL(req.url()), path = decodeURIComponent(url.pathname);
    calls.push({ path, method: req.method(), query: url.searchParams });
    if (path === "/api/v1/auth/me") return route.fulfill({ json: member });
    if (path === "/api/v1/auth/csrf") return route.fulfill({ json: { token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" } });
    if (path === "/api/v1/me/settings") return route.fulfill({ json: { version: 0, values: { theme: "light" } } });
    if (path === "/api/v1/auth/activity" || path === "/api/v1/events") return route.fulfill({ status: 204 });
    if (path === "/api/v1/chat/status") return route.fulfill({ json: { available: false, state: "NOT_CONFIGURED", message: "합성 소개 챗봇 미연결" } });
    if (path === "/api/v1/review-activity/games/570") return route.fulfill({ json: {
      state: "NOT_CONFIGURED", appId: 570, days: Number(url.searchParams.get("days")), asOf,
      lastCollectedAt: null, timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul",
      periods: [], daily: [], limitations: ["합성 리뷰 수 지표 미연결"],
    } });
    if (path === "/api/v1/games" || path === "/api/v1/games/search") {
      if (options.gamesFailure) return route.fulfill({ status: 503, json: { code: "DATA_SOURCE_ERROR", status: 503, traceId: "synthetic-source-error" } });
      return route.fulfill({ json: { content: [], page: { number: Number(url.searchParams.get("page") ?? 0), size: 20, totalElements: 0, totalPages: 0 }, asOf, dataStatus: "EMPTY", freshness: "UNASSESSED" } });
    }
    if (path === "/api/v1/games/classifications" || path === "/api/v1/games/steam-tags")
      return route.fulfill({ json: { state: "EMPTY", options: [], meaning: "합성 빈 분류·태그 목록" } });
    if (path === "/api/v1/games/steam:570") return route.fulfill({ json: {
      game, asOf, youtubePreviewAvailability: "PENDING_CONTRACT",
      steamPreview: { appId: 570, days: 30, dataStatus: "AVAILABLE", freshnessStatus: "UNASSESSED", lastObservedAt: asOf,
        points: [{ scheduledAt: asOf, observedAt: asOf, playerCount: 0 }] },
    } });
    if (path === "/api/v1/games/steam:570/youtube-publications") return route.fulfill({ json: {
      appId: 570, days: Number(url.searchParams.get("days") ?? 30), asOf, timezone: "Asia/Seoul",
      dataStatus: "PENDING_CONTRACT", coverage: "UNASSESSED", points: [], missingPublishedAt: null,
      selectedDate: null, videos: null, videoScope: "date", summary: null,
    } });
    if (path === "/api/v1/charts/steam/ranking-periods") return route.fulfill({ json: {
      asOf, dataStatus: "EMPTY", periodBasis: "OBSERVED_SOURCE_PERIODS_UTC", content: [],
    } });
    if (path === "/api/v1/charts/steam/app-types") return route.fulfill({ json: {
      asOf, dataStatus: "EMPTY", composition: { total: 0, games: 0, nonGames: 0, unknown: 0, gameRatio: null, nonGameRatio: null, unknownRatio: null },
    } });
    if (path === "/api/v1/charts/steam/ccu") return route.fulfill({ json: {
      asOf, days: Number(url.searchParams.get("days") ?? 7), population: "EXPLICIT_REQUESTED_STEAM_APP_IDS", freshness: "UNASSESSED",
      recent: [{ appId: 570, availability: "UNAVAILABLE", reason: "INSUFFICIENT_OBSERVATIONS", previousSlot: null, currentSlot: null, previous: null, current: null, difference: null, percent: null, elapsedSeconds: null }],
      exact24Hours: { requested: 1, comparable: 0, up: 0, down: 0, same: 0, excluded: 1,
        comparisons: [{ appId: 570, availability: "UNAVAILABLE", reason: "NO_OBSERVATION", previousSlot: null, currentSlot: null, previous: null, current: null, difference: null, percent: null, elapsedSeconds: null }] },
    } });
    if (path === "/api/v1/review-insights/games/570/keywords") return route.fulfill({ json: {
      state: "NO_DATA", appId: 570, days: Number(url.searchParams.get("days")), snapshotId: null, contextDigest: null,
      asOf: null, window: null, availableWindow: null, sourceCoverage: "UNAVAILABLE", method: "review-eojeol-incidence-v1",
      stopwordPolicy: "fixed-korean-general-words-v1", modelIndependent: true, totalReviews: 0, currentReviews: 0,
      currentWindowCovered: false, previousWindow: null, previousWindowCovered: false, previousReviews: null,
      comparisonState: "BASELINE_UNAVAILABLE", terms: [], selectedTerm: null, daily: [], limitations: [], message: "합성 어절 원천 미제공",
    } });
    if (path === "/api/v1/games/steam:570/events") return route.fulfill({ json: {
      state: "NO_SNAPSHOT", appId: 570, gameId: "steam:570", days: Number(url.searchParams.get("days")),
      asOf: null, window: null, sourceCoverage: null, events: null, method: null, limitations: [], message: "합성 공지 원천 미제공",
    } });
    if (path === "/api/v1/review-insights/games") return route.fulfill({ json: {
      state: options.reviewState ?? "NO_DATA", games: [], genres: [], message: "합성 리뷰 분석 자료 없음. 수집·분석 완료를 뜻하지 않습니다.",
    } });
    if (path === "/api/v1/market-insights/scopes") return route.fulfill({ json: {
      state: options.marketState ?? "EMPTY", scopes: [], message: "합성 태그 집계 자료 없음. 실제 CCU가 0이라는 뜻이 아닙니다.",
    } });
    unknown.push(path); return route.fulfill({ status: 404, json: { code: "NOT_FOUND" } });
  });
  return {
    calls,
    async healthy() {
      expect(unknown, "No fabricated detail or chat requests").toEqual([]);
      expect(outside, "No external network requests").toEqual([]);
      expect(pageErrors, "No browser exceptions").toEqual([]);
      expect(consoleErrors, "No unrelated console errors").toEqual([]);
      expect(calls.filter(call => /\/chat\/(?:context|answers)$/.test(call.path))).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    },
  };
}

test("synthetic HTTP: an empty game catalog keeps search, period changes and navigation usable", async ({ page }, testInfo) => {
  const f = await contracts(page);
  await page.goto("/games");
  await expect(page.getByRole("heading", { name: "관측 게임 탐색", exact: true })).toBeVisible();
  await expect(page.getByText("표시할 관측 데이터가 없습니다.", { exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "데이터 판정 기간" }).selectOption("7");
  const search = page.getByRole("searchbox", { name: "게임명 검색" });
  await search.fill("Synthetic missing game");
  await page.getByRole("button", { name: "검색", exact: true }).click();
  await expect(page).toHaveURL(/q=Synthetic/);
  await expect(page.getByText("표시할 관측 데이터가 없습니다.", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "다음", exact: true })).toBeDisabled();
  expect(f.calls.some(call => call.path === "/api/v1/games/search")).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("synthetic-empty-game-catalog.png"), fullPage: true });
  await f.healthy();
});

test("synthetic HTTP: empty weekly options and missing CCU observations do not create rankings or zero growth", async ({ page }) => {
  const f = await contracts(page);
  await page.goto("/charts/steam");
  await expect(page.getByRole("heading", { name: "Steam 트렌드 차트", exact: true })).toBeVisible();
  await expect(page.getByText("표시할 관측 데이터가 없습니다.", { exact: true })).toBeVisible();
  const scopes = page.getByRole("combobox", { name: "관측 원천 / 범주", exact: true });
  expect(await scopes.locator("option").count()).toBeLessThanOrEqual(1);
  await page.getByRole("combobox", { name: "지역", exact: true }).selectOption("UNSPECIFIED");
  await page.getByRole("textbox", { name: "비교할 Steam app ID", exact: true }).fill("570");
  await page.getByRole("button", { name: "관측 비교", exact: true }).click();
  await expect(page).toHaveURL(/appIds=570/);
  await expect(page.getByText(/INSUFFICIENT_OBSERVATIONS/)).toBeVisible();
  await expect(page.getByText(/비교 가능 0, 제외 1/)).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(f.calls.filter(call => call.path === "/api/v1/charts/steam/rankings")).toHaveLength(0);
  await f.healthy();
});

test("synthetic HTTP: empty or unconfigured review catalogs make no invented detail or chat requests", async ({ page }) => {
  const options: FixtureOptions = { reviewState: "NO_DATA" }, f = await contracts(page, options);
  await page.goto("/review-insights?appId=570&days=7");
  await expect(page.getByRole("heading", { name: "선택한 기간의 공개 분석 자료가 없습니다.", exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "리뷰 분석 기간", exact: true }).selectOption("30");
  await expect(page).toHaveURL(/days=30/);
  await expect(page.getByRole("combobox", { name: "리뷰 분석 게임", exact: true })).toBeDisabled();
  options.reviewState = "NOT_CONFIGURED";
  await page.reload();
  await expect(page.getByRole("heading", { name: "리뷰 분석 자료가 아직 연결되지 않았습니다.", exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(f.calls.filter(call => /^\/api\/v1\/review-insights\/games\/\d+$/.test(call.path))).toHaveLength(0);
  expect(f.calls.filter(call => call.path.startsWith("/api/v1/review-insights/chat/"))).toHaveLength(0);
  await f.healthy();
});

test("synthetic HTTP: empty or unconfigured market catalogs ignore stale current selections without a detail lookup", async ({ page }) => {
  const options: FixtureOptions = { marketState: "EMPTY" }, f = await contracts(page, options);
  // No explicit runId: a missing current catalog is not a pinned historical run.
  await page.goto("/market-insights?profile=synthetic-current&tagId=701");
  await expect(page.getByRole("heading", { name: "게시된 태그 집계가 없습니다.", exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Steam 태그", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "최신 게시 자료 확인", exact: true }).click();
  options.marketState = "NOT_CONFIGURED";
  await page.reload();
  await expect(page.getByRole("heading", { name: "태그 시장 분석이 아직 연결되지 않았습니다.", exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(f.calls.filter(call => call.path === "/api/v1/market-insights")).toHaveLength(0);
  expect(f.calls.filter(call => call.path.startsWith("/api/v1/market-insights/chat/"))).toHaveLength(0);
  await f.healthy();
});

test("synthetic HTTP: real analysis routes keep missing source states and an actual observed zero distinct", async ({ page }) => {
  const f = await contracts(page);
  await page.goto("/games/steam:570/reactions?days=7");
  await expect(page).toHaveURL(/review-insights\?appId=570&days=7/);
  await expect(page.getByRole("heading", { name: "선택한 기간의 공개 분석 자료가 없습니다.", exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "리뷰 분석 기간", exact: true }).selectOption("30");
  await page.getByRole("link", { name: "이 게임 관측 정보", exact: true }).click();
  await page.getByRole("link", { name: "키워드 분석 →", exact: true }).click();
  await expect(page).toHaveURL(/keywords\?days=30/);
  await expect(page.getByRole("heading", { name: "어절 집계 데이터 없음", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Steam 공지 →", exact: true }).click();
  await expect(page.getByRole("heading", { name: "게임 공지 미제공", exact: true })).toBeVisible();
  await expect(page.getByText("확인되지 않은 공지를 0개로 표시하지 않습니다.", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "← 게임 상세", exact: true }).click();
  await expect(page.getByRole("heading", { name: game.name, exact: true })).toBeVisible();
  await expect(page.locator(".insight-metric-card").filter({ hasText: "마지막 관측 CCU" }).first().locator("strong")).toHaveText("0");
  await expect(page.locator(".insight-metric-card").filter({ hasText: "신규 YouTube 영상" }).first().locator("strong")).not.toHaveText("0");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await f.healthy();
});

test("synthetic HTTP: a real source-error response remains an alert until an explicit successful retry", async ({ page }) => {
  const options: FixtureOptions = { gamesFailure: true }, f = await contracts(page, options);
  await page.goto("/games");
  // Authentication establishes a new resource generation and may legitimately
  // requery the public catalog. Observe the resulting baseline rather than
  // assuming that startup always makes exactly one HTTP request.
  await expect(page.getByRole("button", { name: "로그아웃", exact: true })).toBeVisible();
  const alert = page.getByRole("alert");
  await expect(alert.getByRole("heading", { name: "데이터를 불러오지 못했습니다.", exact: true })).toBeVisible();
  await expect(page.getByText("표시할 관측 데이터가 없습니다.", { exact: true })).toHaveCount(0);
  const beforeRetry = f.calls.filter(call => call.path === "/api/v1/games").length;
  expect(beforeRetry).toBeGreaterThan(0);
  await expect(alert.getByRole("button", { name: "다시 시도", exact: true })).toBeEnabled();
  await expect(alert.getByRole("heading", { name: "데이터를 불러오지 못했습니다.", exact: true })).toBeVisible();
  options.gamesFailure = false;
  await alert.getByRole("button", { name: "다시 시도", exact: true }).click();
  await expect(page.getByText("표시할 관측 데이터가 없습니다.", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(f.calls.filter(call => call.path === "/api/v1/games").length).toBeGreaterThan(beforeRetry);
  await f.healthy();
});
