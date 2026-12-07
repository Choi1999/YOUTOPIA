import { expect, test, type Page } from "@playwright/test";

// Invented aggregate values and games. These contracts do not establish live
// source collection, model predictions or production deployment acceptance.
const cutoff = Date.parse("2026-12-07T02:00:00Z"), DAY = 86400000, KST = 9 * 3600000;
const iso = (value: number) => new Date(value).toISOString();
type Mode = "complete" | "partial" | "unknown" | "zero";

function activity(appId: number, days: 7 | 30, mode: Mode) {
  const known = mode !== "unknown", complete = mode === "complete" || mode === "zero";
  const zero = mode === "zero", week = zero ? 0 : appId === 10 ? 3 : 7;
  const previous = zero ? 0 : appId === 10 ? 2 : 4, month = zero ? 0 : appId === 10 ? 10 : 14;
  const coverage = complete ? "COMPLETE_FOR_QUERY" : known ? "PARTIAL" : "UNAVAILABLE";
  const periods = ([7, 30] as const).map(period => {
    const current = period === 7 ? week : month;
    return {
      days: period, currentWindow: { from: iso(cutoff - period * DAY), to: iso(cutoff) },
      previousWindow: { from: iso(cutoff - 2 * period * DAY), to: iso(cutoff - period * DAY) },
      currentObserved: known ? current : null, previousObserved: known ? previous : null,
      currentCoverage: coverage, previousCoverage: coverage,
      comparisonState: complete ? previous === 0 ? "ZERO_BASELINE" : "READY" : known ? "COVERAGE_INSUFFICIENT" : "UNAVAILABLE",
      changeCount: complete ? current - previous : null,
      changePercent: complete && previous > 0 ? (current - previous) * 100 / previous : null,
    };
  });
  const daily = [], start = cutoff - days * DAY;
  for (let midnight = Math.floor((start + KST) / DAY) * DAY - KST; midnight < cutoff; midnight += DAY) {
    const from = Math.max(start, midnight), to = Math.min(cutoff, midnight + DAY);
    const events = [[cutoff - DAY, week], [cutoff - 8 * DAY, previous], [cutoff - 29 * DAY, month - week - previous]];
    const count = events.filter(([at]) => at >= from && at < to).reduce((total, [, n]) => total + n, 0);
    daily.push({ date: iso(midnight + KST).slice(0, 10), window: { from: iso(from), to: iso(to) },
      count: known ? count : null, coverage, completeDay: from === midnight && to === midnight + DAY });
  }
  return { state: complete ? "READY" : known ? "PARTIAL" : "NO_DATA", appId, days,
    asOf: iso(cutoff), lastCollectedAt: "2026-12-07T01:00:00Z", timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul",
    periods, daily, limitations: ["합성 HTTP 작성량 자료이며 실제 수집·모델 판독 결과가 아닙니다."] };
}

function detail(appId: number) {
  const unavailable = { availability: "UNAVAILABLE", value: null, observedAt: null };
  return {
    asOf: iso(cutoff), youtubePreviewAvailability: "PENDING_CONTRACT",
    game: { gameId: `steam:${appId}`, steamAppId: appId, name: `Synthetic Publication Game ${appId}`,
      developers: { availability: "UNAVAILABLE", value: null }, releaseAt: { availability: "UNAVAILABLE", value: null },
      steamConnection: "CONNECTED", youtubeConnection: "PENDING_CONTRACT", currentCcu: unavailable, peak24h: unavailable,
      newYoutubeVideos: { availability: "PENDING_CONTRACT", value: null, observedAt: null },
      reviewAvailability: "UNAVAILABLE", analysisAvailability: "UNAVAILABLE", gameEventAvailability: "UNAVAILABLE",
      freshness: "UNASSESSED", evidence: { steam: "UNAVAILABLE", youtube: "PENDING_CONTRACT", completeness: "PARTIAL", days: 30, group: 2, latestDataAt: null } },
    steamPreview: { appId, days: 30, dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] },
  };
}

async function contracts(page: Page, options: { mode: Mode }) {
  const calls: { path: string; method: string; days: string | null }[] = [];
  const unknown: string[] = [], outside: string[] = [], errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === "http://127.0.0.1:4196") return route.continue();
    if (url.hostname === "fonts.googleapis.com" && request.resourceType() === "stylesheet")
      return route.fulfill({ contentType: "text/css", body: "/* Synthetic local font stylesheet. */" });
    outside.push(url.origin); return route.abort();
  });
  await page.route("**/api/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = decodeURIComponent(url.pathname);
    calls.push({ path, method: request.method(), days: url.searchParams.get("days") });
    if (path === "/api/v1/auth/me") return route.fulfill({ json: {
      kind: "USER", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1",
    } });
    if (path === "/api/v1/auth/csrf") return route.fulfill({ json: { token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" } });
    if (path === "/api/v1/me/settings") return route.fulfill({ json: { version: 0, values: { theme: "light" } } });
    if (path === "/api/v1/auth/activity" || path === "/api/v1/events") return route.fulfill({ status: 204 });
    if (path === "/api/v1/chat/status") return route.fulfill({ json: { available: false, state: "NOT_CONFIGURED", message: "합성 챗봇 미연결" } });
    const game = path.match(/^\/api\/v1\/games\/steam:(10|427520)$/);
    if (game) return route.fulfill({ json: detail(Number(game[1])) });
    const publication = path.match(/^\/api\/v1\/games\/steam:(10|427520)\/youtube-publications$/);
    if (publication) return route.fulfill({ json: { appId: Number(publication[1]), days: Number(url.searchParams.get("days") ?? 30),
      asOf: iso(cutoff), timezone: "Asia/Seoul", dataStatus: "PENDING_CONTRACT", coverage: "UNASSESSED", points: [],
      missingPublishedAt: null, selectedDate: null, videos: null, videoScope: "date", summary: null } });
    const review = path.match(/^\/api\/v1\/review-activity\/games\/(10|427520)$/);
    if (review) return route.fulfill({ json: activity(Number(review[1]), Number(url.searchParams.get("days")) as 7 | 30, options.mode) });
    const ccu = path.match(/^\/api\/v1\/steam\/apps\/(10|427520)\/ccu$/);
    if (ccu) return route.fulfill({ json: { appId: Number(ccu[1]), days: Number(url.searchParams.get("days") ?? 7),
      dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] } });
    unknown.push(path); return route.fulfill({ status: 404, json: { code: "NOT_FOUND" } });
  });
  return {
    calls,
    async healthy() {
      expect(unknown).toEqual([]); expect(outside).toEqual([]); expect(errors).toEqual([]);
      expect(calls.filter(call => /\/chat\/(?:context|answers)$/.test(call.path))).toEqual([]);
      expect(calls.filter(call => call.path.startsWith("/api/v1/review-insights/"))).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    },
  };
}

test("synthetic HTTP: two game pages expose publication counts without model analysis", async ({ page }, info) => {
  const f = await contracts(page, { mode: "complete" });
  for (const [appId, count] of [[10, 3], [427520, 7]]) {
    await page.goto(`/games/steam:${appId}?days=7`);
    await expect(page.getByRole("heading", { name: `Synthetic Publication Game ${appId}`, exact: true })).toBeVisible();
    const panel = page.getByRole("region", { name: "게임별 최근 리뷰 수", exact: true });
    await expect(panel.getByLabel("최근 7일 리뷰 수 지표").locator("strong")).toHaveText(`${count}개`);
    await expect(panel.getByText(/모델 분석이 완료되지 않은 리뷰도/)).toBeVisible();
    await expect(panel.getByRole("img", { name: "게임별 일별 작성 리뷰 수 (KST)" })).toBeVisible();
    await expect(page.getByText("분석 자료 미연결", { exact: true })).toBeVisible();
  }
  await page.screenshot({ path: info.outputPath("synthetic-review-activity-two-games.png"), fullPage: true });
  await f.healthy();
});

test("synthetic HTTP: period switch, partial samples, unavailable counts and confirmed zero stay distinct", async ({ page }) => {
  const options: { mode: Mode } = { mode: "partial" }, f = await contracts(page, options);
  await page.goto("/games/steam:10/steam?days=7");
  const panel = page.getByRole("region", { name: "게임별 최근 리뷰 수", exact: true });
  await expect(panel.getByLabel("최근 7일 리뷰 수 지표").locator("strong")).toHaveText("3개");
  await expect(panel.getByText("부분 수집 · 확보된 리뷰만 집계", { exact: true }).first()).toBeVisible();
  await expect(panel.getByLabel("최근 7일 리뷰 수 지표").getByText("증감: 미제공 · 증감률: 미제공", { exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "관측 기간", exact: true }).selectOption("30");
  await expect(page).toHaveURL(/days=30/);
  await expect(panel.getByRole("figure").getByText("최근 30일 · 일별 작성 리뷰 수(KST)", { exact: true })).toBeVisible();
  expect(f.calls.some(call => call.path === "/api/v1/review-activity/games/10" && call.days === "30")).toBe(true);
  options.mode = "unknown";
  await page.reload();
  await expect(panel.getByLabel("최근 7일 리뷰 수 지표").locator("strong")).toHaveText("미제공");
  await expect(panel.getByRole("status")).toHaveText("선택 기간의 수집 자료가 없습니다. 과거 수집 자료를 최근 리뷰로 표시하지 않습니다.");
  options.mode = "zero";
  await page.reload();
  const week = panel.getByLabel("최근 7일 리뷰 수 지표");
  await expect(week.locator("strong")).toHaveText("0개");
  await expect(week.getByText("조회 조건 안에서 확인된 0개입니다.", { exact: true })).toBeVisible();
  await expect(week.getByText("직전 기간 0개로 증감률을 계산하지 않습니다.", { exact: true })).toBeVisible();
  await f.healthy();
});
