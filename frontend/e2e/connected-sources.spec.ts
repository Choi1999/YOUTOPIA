import { expect, test } from "@playwright/test";

// The explicit packaged runner owns the invented database/review/news fixtures.
// API responses remain real Spring HTTP; only the external font is replaced locally.
test("actual Spring sources connect dashboard, review words, pinned analysis and dated announcements", async ({ page }, testInfo) => {
  test.skip(process.env.YOUTOPIA_REAL_E2E !== "true", "Requires the isolated packaged-JAR runner");
  const outside: string[] = [], errors: string[] = [], paid: string[] = [];
  let dialogs = 0;
  const origin = new URL(testInfo.project.use.baseURL!).origin;
  page.on("pageerror", error => errors.push(error.message));
  page.on("dialog", async dialog => { dialogs++; await dialog.dismiss(); });
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (/\/chat\/(?:context|answers)$/.test(path)) paid.push(path);
  });
  await page.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === origin) return route.continue();
    if (url.protocol === "https:" && url.hostname === "fonts.googleapis.com" && request.resourceType() === "stylesheet")
      return route.fulfill({ status: 200, contentType: "text/css", body: "/* Local synthetic font replacement. */" });
    outside.push(url.origin);
    return route.abort();
  });

  const catalogResponse = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === "/api/v1/games" && url.searchParams.get("size") === "1";
  });
  const reviewsResponse = page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/review-insights/games");
  const marketResponse = page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/market-insights");
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "게임 활동 현황", exact: true })).toBeVisible();
  const catalog = await catalogResponse, reviews = await reviewsResponse, market = await marketResponse;
  for (const response of [catalog, reviews, market]) expect(response.status()).toBe(200);
  const catalogData = await catalog.json(), reviewData = await reviews.json(), marketData = await market.json();
  expect(catalogData.page.totalElements).toBe(3);
  expect(reviewData.games).toHaveLength(1);
  expect(marketData).toMatchObject({ state: "READY", runId: "9001" });
  await expect(page.getByRole("article", { name: "카탈로그 등록 게임", exact: true }).locator("strong")).toHaveText("3개");
  await expect(page.getByRole("article", { name: "리뷰 분석 게시 게임", exact: true }).locator("strong")).toHaveText("1개");
  await expect(page.getByLabel("선택 고정 집계 수치")).toContainText("40.125명");
  await page.screenshot({ path: testInfo.outputPath("connected-dashboard.png"), fullPage: true });

  await page.getByRole("link", { name: "리뷰 작성 수·게임 관측 →", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Browser Arena", exact: true })).toBeVisible();
  const wordsResponse = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === "/api/v1/review-insights/games/570/keywords" && url.searchParams.get("days") === "7";
  });
  await page.getByRole("link", { name: "키워드 분석 →", exact: true }).click();
  const words = await wordsResponse;
  expect(words.status()).toBe(200);
  expect(words.headers()["cache-control"]).toBe("no-store");
  const wordData = await words.json();
  expect(wordData).toMatchObject({ appId: 570, days: 7, modelIndependent: true,
    sourceCoverage: "PARTIAL", currentReviews: 2, method: "review-eojeol-incidence-v1" });
  const snapshot = wordData.snapshotId;
  expect(snapshot).toBe(reviewData.games[0].snapshotId);
  expect(wordData.terms.find((term: { term: string }) => term.term === "음악이")).toMatchObject({ reviewCount: 1, sharePercent: 50 });
  await expect(page.locator(".keyword-counts > div").filter({ hasText: "선택 기간 원문 리뷰" }).locator("dd")).toHaveText("2개");
  const selectedResponse = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === "/api/v1/review-insights/games/570/keywords"
      && url.searchParams.get("term") === "음악이" && url.searchParams.get("snapshotId") === snapshot;
  });
  await page.getByRole("button", { name: "음악이", exact: true }).click();
  const selected = await selectedResponse;
  expect(selected.status()).toBe(200);
  const selectedData = await selected.json();
  expect(selectedData).toMatchObject({ snapshotId: snapshot, selectedTerm: "음악이", currentReviews: 2 });
  expect(selectedData.daily.reduce((sum: number, day: { termReviewCount: number }) => sum + day.termReviewCount, 0)).toBe(1);
  await expect(page).toHaveURL(new RegExp("snapshotId=" + snapshot));
  expect(new URL(page.url()).searchParams.get("keywordTerm")).toBe("음악이");
  const daily = page.getByRole("table", { name: "작성일별 집계 상세 · KST", exact: true });
  const datedRow = daily.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "2026-11-28", exact: true }) });
  await expect(datedRow.getByRole("cell")).toHaveText(["1개", "1개", "하루 전체"]);
  await expect(page.getByRole("img", { name: "일별 리뷰 작성 수와 선택 어절 등장 수", exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("connected-review-words.png"), fullPage: true });

  await page.getByRole("link", { name: "리뷰 인사이트 →", exact: true }).click();
  await expect(page).toHaveURL(new RegExp("/review-insights\\?appId=570&days=7&snapshotId=" + snapshot));
  await expect(page.getByRole("heading", { name: "Packaged Synthetic Game · 최근 7일 리뷰 분석", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "이 게임 관측 정보", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Browser Arena", exact: true })).toBeVisible();
  const newsResponse = page.waitForResponse(response => {
    const url = new URL(response.url());
    return decodeURIComponent(url.pathname) === "/api/v1/games/steam:570/events" && url.searchParams.get("days") === "7";
  });
  await page.getByRole("link", { name: "Steam 공지 →", exact: true }).click();
  const news = await newsResponse;
  expect(news.status()).toBe(200);
  expect(news.headers()["cache-control"]).toBe("no-store");
  expect(await news.json()).toMatchObject({ state: "READY", appId: 570, days: 7,
    asOf: "2026-11-30T00:00:00Z", sourceCoverage: "BOUNDED_FEED_SAMPLE",
    events: [{ title: "합성 공식 공지", publishedAt: "2026-11-29T00:00:00Z" }] });
  const source = page.getByRole("link", { name: "합성 공식 공지 · 원문 열기", exact: true });
  await expect(source).toHaveAttribute("href", "https://store.steampowered.com/news/app/570/view/991001");
  await expect(source).toHaveAttribute("target", "_blank");
  await expect(source).toHaveAttribute("rel", "noopener noreferrer");
  await expect(page.getByText(/자료 수집 기준.*2026.*최근 7일/)).toBeVisible();
  await expect(page.getByText("격리된 브라우저 검사용 합성 공지입니다.", { exact: true })).toBeVisible();
  await expect(page.locator(".game-news-summary img,.game-news-summary script")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("connected-official-news.png"), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  expect(outside).toEqual([]);
  expect(errors).toEqual([]);
  expect(paid).toEqual([]);
  expect(dialogs).toBe(0);
});
