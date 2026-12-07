import { expect, test, type Page } from "@playwright/test";
import type { Game, Identity } from "../src/service/api";

const stamp = "2026-12-07T10:00:00Z";
const user: Identity = { kind: "USER", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1" };
const admin: Identity = { ...user, kind: "ADMIN", adminGeneration: "2" };
const listPath = "/games?days=7&sort=name&direction=ASC&page=0&size=20&tagId=ALL";
const savedAnswer = "합성 HTTP로만 생성한 이전 대화입니다.";

function game(index: number): Game {
  const absent = { availability: "UNAVAILABLE", value: null, observedAt: null };
  return { gameId: `steam:${100 + index}`, steamAppId: 100 + index, name: `Synthetic Navigation Game ${String(index).padStart(2, "0")}`,
    developers: { availability: "AVAILABLE", value: ["Synthetic Studio"] }, releaseAt: { availability: "UNAVAILABLE", value: null },
    steamConnection: "CONNECTED", youtubeConnection: "PENDING_CONTRACT", currentCcu: absent, peak24h: absent,
    newYoutubeVideos: absent, freshness: "UNASSESSED", reviewAvailability: "UNAVAILABLE", analysisAvailability: "UNAVAILABLE",
    gameEventAvailability: "UNAVAILABLE", evidence: { steam: "EMPTY", youtube: "PENDING_CONTRACT", completeness: "PARTIAL", days: 7, group: 2, latestDataAt: null } };
}

function deferred() {
  let resolve!: () => void;
  return { promise: new Promise<void>(done => { resolve = done; }), release: () => resolve() };
}

type Options = { identity: Identity | null; logoutGate?: Promise<void>; meGate?: Promise<void>; listGate?: Promise<void>; logoutFails?: boolean };

async function contracts(page: Page, options: Options) {
  const calls: string[] = [], unknown: string[] = [], outside: string[] = [], errors: string[] = [];
  let completedMe = 0;
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === "http://127.0.0.1:4197") return route.continue();
    if (url.hostname === "fonts.googleapis.com" || url.hostname === "fonts.gstatic.com")
      return route.fulfill({ contentType: "text/css", body: "/* Local synthetic font response. */" });
    outside.push(url.origin);
    return route.abort();
  });
  await page.route("**/api/v1/**", async route => {
    const request = route.request(), url = new URL(request.url()), path = decodeURIComponent(url.pathname);
    calls.push(path);
    if (path === "/api/v1/auth/me") {
      if (options.meGate) await options.meGate;
      ++completedMe;
      return options.identity ? route.fulfill({ json: options.identity })
        : route.fulfill({ status: 401, json: { code: "AUTHENTICATION_REQUIRED" } });
    }
    if (path === "/api/v1/auth/csrf") return route.fulfill({ json: { token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" } });
    if (path === "/api/v1/admin/auth/login") {
      options.identity = admin;
      return route.fulfill({ json: admin });
    }
    if (path === "/api/v1/auth/logout") {
      if (options.logoutGate) await options.logoutGate;
      if (options.logoutFails) return route.fulfill({ status: 503, json: { code: "SERVICE_UNAVAILABLE" } });
      options.identity = null;
      return route.fulfill({ status: 204 });
    }
    if (path === "/api/v1/me/settings") return route.fulfill({ json: { version: 0, values: { theme: "light" } } });
    if (path === "/api/v1/auth/activity" || path === "/api/v1/events") return route.fulfill({ status: 204 });
    if (path === "/api/v1/chat/status") return route.fulfill({ json: { available: true, state: "READY", message: "합성 대화만 제공" } });
    if (path === "/api/v1/chat/answers") {
      const body = request.postDataJSON() as { requestId: string; questionId: string };
      return route.fulfill({ json: { ...body, text: savedAnswer, replayed: false, basis: "GENERAL_METRIC_EXPLANATION_NO_GAME_DATA" } });
    }
    if (path === "/api/v1/games/classifications") return route.fulfill({ json: { state: "AVAILABLE", options: [], meaning: "합성 수집 분류" } });
    if (path === "/api/v1/games/steam-tags") return route.fulfill({ json: { state: "AVAILABLE", options: [], meaning: "합성 Steam 태그" } });
    if (path === "/api/v1/games") {
      if (options.listGate) await options.listGate;
      return route.fulfill({ json: { content: Array.from({ length: 20 }, (_, i) => game(i + 1)),
        page: { number: 0, size: 20, totalElements: 20, totalPages: 1 }, asOf: stamp, dataStatus: "AVAILABLE", freshness: "UNASSESSED" } });
    }
    const detail = path.match(/^\/api\/v1\/games\/steam:(1\d\d)$/);
    if (detail) return route.fulfill({ json: { game: game(Number(detail[1]) - 100), asOf: stamp,
      youtubePreviewAvailability: "PENDING_CONTRACT", steamPreview: { appId: Number(detail[1]), days: 30,
        dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] } } });
    if (/^\/api\/v1\/games\/steam:1\d\d\/youtube-publications$/.test(path)) return route.fulfill({ json: {
      appId: Number(path.split("/")[4].slice(6)), days: 7, asOf: stamp, timezone: "Asia/Seoul", dataStatus: "PENDING_CONTRACT",
      coverage: "UNASSESSED", missingPublishedAt: null, selectedDate: null, points: [], videos: null, summary: null } });
    if (/^\/api\/v1\/review-activity\/games\/1\d\d$/.test(path)) return route.fulfill({ json: {
      state: "NOT_CONFIGURED", appId: Number(path.split("/").pop()), days: Number(url.searchParams.get("days") ?? 7), asOf: stamp, lastCollectedAt: null,
      timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul", periods: [], daily: [], limitations: [] } });
    if (path === "/api/v1/admin/members") return route.fulfill({ json: { content: [], page: { number: 0, size: 20, totalElements: 0, hasNext: false } } });
    if (path === "/api/v1/admin/usage") return route.fulfill({ status: 503, json: { code: "SYNTHETIC_USAGE_UNAVAILABLE" } });
    unknown.push(path);
    return route.fulfill({ status: 404, json: { code: "NOT_FOUND" } });
  });
  return {
    count: (path: string) => calls.filter(call => call === path).length,
    completedMe: () => completedMe,
    async healthy() {
      expect(unknown).toEqual([]);
      expect(outside).toEqual([]);
      expect(errors).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    },
  };
}

async function loadedList(page: Page) {
  await expect(page.getByRole("heading", { name: "관측 게임 탐색", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: game(20).name, exact: true })).toHaveCount(1);
}

async function markDocument(page: Page) {
  await page.evaluate(() => Reflect.set(window, "navigationDocumentMarker", "same-built-spa"));
}

async function sameDocument(page: Page) {
  expect(await page.evaluate(() => Reflect.get(window, "navigationDocumentMarker"))).toBe("same-built-spa");
}

test("guest realm links change the SPA and clear credentials between login forms", async ({ page }, info) => {
  const f = await contracts(page, { identity: null });
  await page.goto(listPath);
  await loadedList(page);
  await markDocument(page);
  await expect(page.getByRole("link", { name: "관리자 로그인", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "로그인", exact: true }).click();
  await expect(page.getByRole("heading", { name: "일반 회원 로그인", exact: true })).toBeVisible();
  await page.getByLabel("이메일 주소", { exact: true }).fill("synthetic@example.invalid");
  await page.getByLabel("비밀번호", { exact: true }).fill("synthetic-member-secret");
  await page.getByRole("button", { name: "비밀번호 보기", exact: true }).click();
  const realms = page.getByRole("navigation", { name: "로그인 계정 선택" });
  await realms.getByRole("link", { name: "관리자 전용 로그인", exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/login$/);
  await expect(page.getByLabel("관리자 로그인명", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("비밀번호", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("비밀번호", { exact: true })).toHaveAttribute("type", "password");
  await expect(realms.getByRole("link", { name: "관리자 전용 로그인", exact: true })).toHaveAttribute("aria-current", "page");
  await page.screenshot({ path: info.outputPath("admin-realm-built-ui.png"), fullPage: true });
  await page.getByLabel("비밀번호", { exact: true }).fill("synthetic-admin-secret");
  await realms.getByRole("link", { name: "일반 회원 로그인", exact: true }).click();
  await expect(page.getByLabel("비밀번호", { exact: true })).toHaveValue("");
  await expect(page).toHaveURL(/\/login$/);
  expect(f.count("/api/v1/auth/login") + f.count("/api/v1/admin/auth/login")).toBe(0);
  await sameDocument(page);
  await f.healthy();
});

test("switching an authenticated user to admin waits for logout success", async ({ page }) => {
  const gate = deferred();
  const f = await contracts(page, { identity: user, logoutGate: gate.promise });
  await page.goto(listPath);
  await loadedList(page);
  await markDocument(page);
  await expect(page.getByText("일반 회원 계정", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "관리자 계정으로 전환", exact: true }).click();
  await expect.poll(() => f.count("/api/v1/auth/logout")).toBe(1);
  expect(new URL(page.url()).pathname).toBe("/games");
  await expect(page.getByRole("heading", { name: "관리자 로그인", exact: true })).toHaveCount(0);
  gate.release();
  await expect(page).toHaveURL(/\/admin\/login$/);
  await expect(page.getByRole("heading", { name: "관리자 로그인", exact: true })).toBeVisible();
  expect(f.count("/api/v1/admin/auth/login")).toBe(0);
  await sameDocument(page);
  await f.healthy();
});

test("a failed logout keeps the current route and exposes an account error", async ({ page }, info) => {
  const f = await contracts(page, { identity: user, logoutFails: true });
  await page.goto(listPath);
  await loadedList(page);
  await markDocument(page);
  await page.getByRole("button", { name: "관리자 계정으로 전환", exact: true }).click();
  await expect(page.locator(".account-action-error")).toBeVisible();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(listPath);
  await expect(page.getByRole("button", { name: "계정 다시 확인", exact: true })).toBeVisible();
  expect(f.count("/api/v1/auth/logout")).toBe(1);
  await sameDocument(page);
  await page.screenshot({ path: info.outputPath("account-switch-error-built-ui.png"), fullPage: true });
  await f.healthy();
});

test("an inline admin entry from a member game page preserves the game, period and list return", async ({ page }, info) => {
  const gate = deferred();
  const f = await contracts(page, { identity: user, logoutGate: gate.promise });
  await page.goto(listPath);
  await loadedList(page);
  await page.getByRole("link", { name: game(16).name, exact: true }).click();
  await expect(page.getByRole("heading", { name: game(16).name, exact: true })).toBeVisible();
  const origin = new URL(page.url()).pathname + new URL(page.url()).search;
  await markDocument(page);
  await page.getByRole("button", { name: "Youtopia 분석 도우미 열기" }).click();
  await page.getByRole("dialog").getByRole("link", { name: "관리자 로그인", exact: true }).click();
  await expect(page.getByRole("heading", { name: "관리자 로그인으로 전환", exact: true })).toBeVisible();
  expect(f.count("/api/v1/auth/logout")).toBe(0);
  await page.getByRole("button", { name: "로그아웃 후 관리자 로그인", exact: true }).click();
  await expect.poll(() => f.count("/api/v1/auth/logout")).toBe(1);
  await expect(page.getByLabel("관리자 로그인명", { exact: true })).toHaveCount(0);
  gate.release();
  await page.getByLabel("관리자 로그인명", { exact: true }).fill("synthetic-operator");
  await page.getByLabel("비밀번호", { exact: true }).fill("synthetic browser admin password");
  await page.getByRole("button", { name: "로그인", exact: true }).click();
  await expect(page.getByRole("heading", { name: game(16).name, exact: true })).toBeVisible();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(origin);
  await expect(page.getByRole("link", { name: "← 게임 목록", exact: true })).toHaveAttribute("href", listPath);
  await page.screenshot({ path: info.outputPath("inline-login-game-return.png"), fullPage: true });
  await sameDocument(page);
  expect(f.count("/api/v1/admin/auth/login")).toBe(1);
  expect(f.count("/api/v1/chat/answers")).toBe(0);
  await f.healthy();
});

test("an opposite-realm login keeps the target form hidden after a failed logout", async ({ page }, info) => {
  const f = await contracts(page, { identity: user, logoutFails: true });
  await page.goto("/admin/login");
  await expect(page.getByRole("heading", { name: "관리자 로그인으로 전환", exact: true })).toBeVisible();
  expect(f.count("/api/v1/auth/logout")).toBe(0);
  await page.getByRole("button", { name: "로그아웃 후 관리자 로그인", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("세션을 다시 확인");
  await expect(page.getByLabel("관리자 로그인명", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("비밀번호", { exact: true })).toHaveCount(0);
  expect(new URL(page.url()).pathname).toBe("/admin/login");
  await expect(page.getByRole("button", { name: "현재 계정으로 계속하기", exact: true })).toBeEnabled();
  await page.screenshot({ path: info.outputPath("realm-switch-failure.png"), fullPage: true });
  expect(f.count("/api/v1/admin/auth/login")).toBe(0);
  await f.healthy();
});

test("Back restores the loaded list position and query after delayed content returns", async ({ page }, info) => {
  const options: Options = { identity: null };
  const f = await contracts(page, options);
  await page.goto(listPath);
  await loadedList(page);
  await markDocument(page);
  const selected = page.getByRole("link", { name: game(16).name, exact: true });
  await selected.scrollIntoViewIfNeeded();
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(300);
  const position = await page.evaluate(() => scrollY);
  await selected.click();
  await expect(page.getByRole("heading", { name: game(16).name, exact: true })).toBeVisible();
  await expect.poll(() => page.evaluate(() => scrollY)).toBeLessThan(2);
  const gate = deferred();
  options.listGate = gate.promise;
  await page.getByRole("button", { name: "← 뒤로", exact: true }).click();
  await expect(page.getByRole("heading", { name: "관측 데이터를 불러오고 있습니다.", exact: true })).toBeVisible();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(listPath);
  gate.release();
  await loadedList(page);
  await expect.poll(async () => Math.abs(await page.evaluate(() => scrollY) - position)).toBeLessThan(3);
  await page.screenshot({ path: info.outputPath("back-restored-list-built-ui.png") });
  await page.goForward();
  await expect(page.getByRole("heading", { name: game(16).name, exact: true })).toBeVisible();
  await sameDocument(page);
  await f.healthy();
});

test("unchanged account focus keeps loaded data, scroll and private chat history", async ({ page }, info) => {
  const options: Options = { identity: admin };
  const f = await contracts(page, options);
  await page.goto(listPath);
  await loadedList(page);
  await page.evaluate(() => scrollTo(0, 650));
  const position = await page.evaluate(() => scrollY);
  await page.getByRole("button", { name: "Youtopia 분석 도우미 열기", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Youtopia 분석 도우미", exact: true });
  await dialog.getByRole("button", { name: "Youtopia는 어떤 프로젝트인가요?", exact: true }).click();
  await expect(dialog.getByText(savedAnswer, { exact: true })).toBeVisible();
  const history = await page.evaluate(() => JSON.stringify(Object.entries(sessionStorage).filter(([key]) => key.startsWith("youtopia-chat:v1:"))));
  const lists = f.count("/api/v1/games"), statusCalls = f.count("/api/v1/chat/status"), me = f.completedMe();
  const gate = deferred();
  options.meGate = gate.promise;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => f.count("/api/v1/auth/me")).toBeGreaterThan(me);
  await expect(dialog.getByText(savedAnswer, { exact: true })).toBeVisible();
  await expect(page.locator(".dashboard-state-panel.state-loading")).toHaveCount(0);
  expect(f.count("/api/v1/games")).toBe(lists);
  expect(f.count("/api/v1/chat/status")).toBe(statusCalls);
  gate.release();
  await expect.poll(() => f.completedMe()).toBeGreaterThan(me);
  await expect(dialog.getByText(savedAnswer, { exact: true })).toBeVisible();
  expect(await page.evaluate(() => JSON.stringify(Object.entries(sessionStorage).filter(([key]) => key.startsWith("youtopia-chat:v1:"))))).toBe(history);
  expect(f.count("/api/v1/chat/answers")).toBe(1);
  expect(f.count("/api/v1/games")).toBe(lists);
  expect(f.count("/api/v1/chat/status")).toBe(statusCalls);
  await page.screenshot({ path: info.outputPath("same-account-focus-built-ui.png") });
  await dialog.getByRole("button", { name: "분석 도우미 닫기", exact: true }).click();
  await expect.poll(async () => Math.abs(await page.evaluate(() => scrollY) - position)).toBeLessThan(3);
  await f.healthy();
});

test("direct-entry Back uses a safe page and admin navigation has one active destination", async ({ page }, info) => {
  const f = await contracts(page, { identity: admin });
  await page.goto("/games/steam:101?days=7");
  await expect(page.getByRole("heading", { name: game(1).name, exact: true })).toBeVisible();
  await page.getByRole("button", { name: "← 뒤로", exact: true }).click();
  await expect(page).toHaveURL(/\/games$/);
  await loadedList(page);
  await page.goto("/admin/users");
  await expect(page.getByRole("heading", { name: "관리자 · 회원 조회", exact: true })).toBeVisible();
  const sidebar = page.getByRole("complementary", { name: "YOUTOPIA 주 탐색" });
  await expect(sidebar.getByRole("link", { name: "회원 조회", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(sidebar.getByRole("link", { name: "이용 현황", exact: true })).not.toHaveAttribute("aria-current", "page");
  await expect(sidebar.getByRole("link", { name: "공개 게임 목록", exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath("admin-navigation-built-ui.png"), fullPage: true });
  await page.getByRole("button", { name: "← 뒤로", exact: true }).click();
  await expect(page).toHaveURL(/\/admin$/);
  await f.healthy();
});
