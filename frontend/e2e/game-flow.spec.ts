import { expect, test, type Page } from "@playwright/test";

const stamp = "2026-12-07T10:00:00Z";
const gameId = 101, gameName = "Synthetic Cross-Page Game";
const listPath = "/games?q=Synthetic&days=7&page=2&size=1&sort=name&direction=ASC&classification=synthetic%7Csales&tagId=701";
const emptyCcu = (days: number) => ({ appId: gameId, days, dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] });
const missing = { availability: "UNAVAILABLE", value: null, observedAt: null };
const game = { gameId: `steam:${gameId}`, steamAppId: gameId, name: gameName,
  developers: { availability: "EMPTY", value: [] }, releaseAt: { availability: "UNAVAILABLE", value: null },
  steamConnection: "CONNECTED", youtubeConnection: "PENDING_CONTRACT", currentCcu: missing, peak24h: missing,
  newYoutubeVideos: missing, freshness: "UNASSESSED", reviewAvailability: "UNAVAILABLE", analysisAvailability: "UNAVAILABLE" };
type Options = { ccuFails?: boolean; publicationApp?: number; publicationDays?: number };

async function contracts(page: Page, options: Options = {}) {
  const calls: string[] = [], unknown: string[] = [], outside: string[] = [], errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === "http://127.0.0.1:4198") return route.continue();
    if (url.hostname === "fonts.googleapis.com" || url.hostname === "fonts.gstatic.com")
      return route.fulfill({ contentType: "text/css", body: "/* Synthetic font response. */" });
    outside.push(url.origin);
    return route.abort();
  });
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url()), path = decodeURIComponent(url.pathname);
    calls.push(path);
    if (path === "/api/v1/auth/me") return route.fulfill({ status: 401, json: { code: "AUTHENTICATION_REQUIRED" } });
    if (path === "/api/v1/auth/csrf") return route.fulfill({ json: { token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" } });
    if (path === "/api/v1/auth/activity" || path === "/api/v1/events") return route.fulfill({ status: 204 });
    if (path === "/api/v1/games/classifications") return route.fulfill({ json: { state: "AVAILABLE",
      options: [{ id: "synthetic|sales", label: "합성 수집 분류" }], meaning: "합성 HTTP 분류" } });
    if (path === "/api/v1/games/steam-tags") return route.fulfill({ json: { state: "AVAILABLE",
      options: [{ tagId: "701", label: "합성 Steam 태그", sourceLanguage: "korean", gameCount: 1, lastSeenAt: stamp, tagLastSeenAt: stamp }], meaning: "합성 HTTP 태그" } });
    if (path === "/api/v1/games") return route.fulfill({ json: { content: [game],
      page: { number: 2, size: 1, totalElements: 3, totalPages: 3 }, asOf: stamp, dataStatus: "AVAILABLE", freshness: "UNASSESSED" } });
    if (path === `/api/v1/games/steam:${gameId}`) return route.fulfill({ json: {
      game, asOf: stamp, youtubePreviewAvailability: "PENDING_CONTRACT", steamPreview: emptyCcu(30) } });
    if (path === `/api/v1/steam/apps/${gameId}/ccu`) return options.ccuFails
      ? route.fulfill({ status: 503, json: { code: "SYNTHETIC_CCU_UNAVAILABLE" } })
      : route.fulfill({ json: emptyCcu(Number(url.searchParams.get("days") ?? 7)) });
    if (path === `/api/v1/review-activity/games/${gameId}`) return route.fulfill({ json: {
      state: "NOT_CONFIGURED", appId: gameId, days: Number(url.searchParams.get("days") ?? 7), asOf: stamp,
      lastCollectedAt: null, timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul", periods: [], daily: [], limitations: [] } });
    if (path === `/api/v1/games/steam:${gameId}/youtube-publications`) return route.fulfill({ json: {
      appId: options.publicationApp ?? gameId, days: options.publicationDays ?? Number(url.searchParams.get("days") ?? 7),
      asOf: stamp, timezone: "Asia/Seoul", dataStatus: "AVAILABLE", coverage: "UNASSESSED", missingPublishedAt: 0,
      selectedDate: "2026-12-07", videoScope: "date", points: [], videos: {
        content: [{ videoId: "abcdefghijk", title: "Synthetic publication target", publishedAt: stamp, firstObservedAt: stamp }],
        page: { number: 0, size: 20, totalElements: 1, hasNext: false } } } });
    if (path === "/api/v1/review-insights/games") return route.fulfill({ json: {
      state: "NOT_CONFIGURED", games: [], genres: [], message: "합성 리뷰 원천 미연결" } });
    if (path === `/api/v1/review-insights/games/${gameId}`) return route.fulfill({ json: {
      state: "NOT_CONFIGURED", appId: gameId, days: Number(url.searchParams.get("days") ?? 7), gameName: null,
      genres: [], limitations: [], aspects: [], metrics: [], evidence: [], message: "합성 리뷰 원천 미연결" } });
    unknown.push(path);
    return route.fulfill({ status: 404, json: { code: "NOT_FOUND" } });
  });
  return {
    count: (path: string) => calls.filter(call => call === path).length,
    async healthy() {
      expect(unknown).toEqual([]);
      expect(outside).toEqual([]);
      expect(errors).toEqual([]);
      expect(calls.filter(path => /\/chat\/(context|answers)$/.test(path))).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    },
  };
}

test("CCU failure leaves sibling game navigation and the selected period available", async ({ page }, info) => {
  const f = await contracts(page, { ccuFails: true });
  await page.goto(`/games/steam:${gameId}/steam?days=7`);
  await expect(page.getByRole("alert").first()).toContainText("데이터를 불러오지 못했습니다");
  await expect(page.getByRole("link", { name: "Steam 리뷰 인사이트 보기", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "YouTube 관측 →", exact: true }).click();
  await expect(page.getByRole("combobox", { name: "게시 영상 기간", exact: true })).toHaveValue("7");
  await expect(page.getByRole("link", { name: "Synthetic publication target", exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath("ccu-failure-youtube-continuation.png"), fullPage: true });
  await f.healthy();
});

test("invalid native-video direct URL exposes its correction input and makes no stats request", async ({ page }, info) => {
  const f = await contracts(page);
  await page.goto("/charts/youtube?videoId=invalid&days=30");
  await expect(page.getByRole("alert")).toContainText("URL의 영상 ID");
  await expect(page.getByLabel("YouTube 영상 ID", { exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "관측 기간", exact: true })).toHaveValue("30");
  expect(f.count("/api/v1/youtube/videos/invalid/observations")).toBe(0);
  await page.screenshot({ path: info.outputPath("invalid-video-correction.png"), fullPage: true });
  await f.healthy();
});

for (const mismatch of [{ publicationApp: 202 }, { publicationDays: 30 }]) {
  test(`publication mismatch ${JSON.stringify(mismatch)} cannot expose another scope's video links`, async ({ page }) => {
    const f = await contracts(page, mismatch);
    await page.goto(`/games/steam:${gameId}/youtube?days=7`);
    await expect(page.getByRole("alert")).toContainText("서버 응답을 확인할 수 없습니다");
    await expect(page.getByRole("link", { name: "Synthetic publication target", exact: true })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "저장된 영상 통계 보기", exact: true })).toHaveCount(0);
    await f.healthy();
  });
}

test("list filters survive game to review to observations and the explicit list return", async ({ page }, info) => {
  const f = await contracts(page);
  await page.goto(listPath);
  await page.getByRole("link", { name: gameName, exact: true }).click();
  await page.getByRole("link", { name: "리뷰 인사이트 →", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/review-insights\\?appId=${gameId}&days=7$`));
  await expect(page.getByRole("link", { name: "이 게임 관측 정보", exact: true })).toHaveAttribute("href", `/games/steam:${gameId}?days=7`);
  await page.getByRole("link", { name: "이 게임 관측 정보", exact: true }).click();
  await expect(page.getByRole("heading", { name: gameName, exact: true })).toBeVisible();
  await page.getByRole("link", { name: "← 게임 목록", exact: true }).click();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(listPath);
  await expect(page.getByLabel("게임명 검색", { exact: true })).toHaveValue("Synthetic");
  await expect(page.getByRole("combobox", { name: "Steam 태그", exact: true })).toHaveValue("701");
  await expect(page.getByRole("combobox", { name: "수집 분류", exact: true })).toHaveValue("synthetic|sales");
  await page.screenshot({ path: info.outputPath("review-roundtrip-restored-filters.png"), fullPage: true });
  await f.healthy();
});

test("an archived review selection survives its game-observation roundtrip", async ({ page }, info) => {
  const f = await contracts(page);
  const archive = `/review-insights?appId=${gameId}&days=7&snapshotId=12345678-1234-4234-8234-123456789abc`;
  await page.goto(archive);
  await page.getByRole("link", { name: "이 게임 관측 정보", exact: true }).click();
  await expect(page.getByRole("heading", { name: gameName, exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "리뷰 인사이트 →", exact: true })).toHaveAttribute("href", archive);
  await page.getByRole("link", { name: "리뷰 인사이트 →", exact: true }).click();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(archive);
  await page.screenshot({ path: info.outputPath("archived-review-roundtrip.png"), fullPage: true });
  await f.healthy();
});
