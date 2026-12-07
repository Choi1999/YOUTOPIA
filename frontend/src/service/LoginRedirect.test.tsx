import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useLayoutEffect } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ServiceApp } from "./ServiceApp";
import { ApiError, serviceApi, type Identity } from "./api";
import { LoginPage } from "../pages/auth/LoginPage";
import { ThemeProvider } from "../theme/ThemeProvider";
import { ServiceSessionContext } from "./SessionProvider";

const member: Identity = { kind: "USER", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1" };
const admin: Identity = { kind: "ADMIN", id: "22222222-2222-4222-8222-222222222222", emailVerified: false, authVersion: "1", adminGeneration: "1" };
const homes = { USER: { path: "/dashboard", title: "게임 활동 현황" }, ADMIN: { path: "/admin", title: "관리자 · 서비스 이용 현황" } };
const emptyMetric = { availability: "UNAVAILABLE", value: null, observedAt: null };
const identity = (kind: "USER" | "ADMIN") => kind === "ADMIN" ? admin : member;

beforeEach(() => {
  sessionStorage.clear();
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "me").mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  vi.spyOn(serviceApi, "login").mockResolvedValue(member);
  vi.spyOn(serviceApi, "logout").mockResolvedValue(undefined);
  vi.spyOn(serviceApi, "settings").mockResolvedValue({ version: 0, values: { theme: "system" } });
  vi.spyOn(serviceApi, "request").mockRejectedValue(new ApiError(503, "SOURCE_UNAVAILABLE"));
  vi.spyOn(serviceApi, "games").mockResolvedValue({ content: [], page: { number: 0, size: 20, totalElements: 0, totalPages: 0 }, asOf: "2026-11-27T00:00:00Z", dataStatus: "EMPTY", freshness: "UNASSESSED" });
  vi.spyOn(serviceApi, "classifications").mockResolvedValue({ state: "EMPTY", options: [], meaning: "" });
  vi.spyOn(serviceApi, "steamTags").mockResolvedValue({ state: "EMPTY", options: [], meaning: "" });
  vi.spyOn(serviceApi, "detail").mockResolvedValue({
    game: { gameId: "steam:570", steamAppId: 570, name: "Synthetic Arena", developers: { availability: "UNAVAILABLE", value: null }, releaseAt: { availability: "UNAVAILABLE", value: null }, steamConnection: "UNAVAILABLE", youtubeConnection: "UNAVAILABLE", currentCcu: emptyMetric, peak24h: emptyMetric, newYoutubeVideos: emptyMetric, freshness: "UNASSESSED" },
    asOf: "2026-11-27T00:00:00Z", youtubePreviewAvailability: "UNAVAILABLE",
    steamPreview: { appId: 570, days: 30, dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] },
  });
  vi.spyOn(serviceApi, "publications").mockResolvedValue({ appId: 570, days: 7, asOf: "2026-11-27T00:00:00Z", timezone: "Asia/Seoul", dataStatus: "PENDING_CONTRACT", coverage: "UNASSESSED", missingPublishedAt: null, selectedDate: "2026-11-27", points: [], videos: null });
  vi.spyOn(serviceApi, "associations").mockResolvedValue({ relevanceVerification: "UNVERIFIED", accelerationAvailability: "UNAVAILABLE", accelerationReason: "", content: [] });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

function open(path: string, from?: unknown, loginReturnState?: unknown) {
  window.history.replaceState({ key: crypto.randomUUID(), usr: from === undefined ? null : { from, loginReturnState } }, "", path);
  return render(<ServiceApp />);
}
async function submit(kind: "USER" | "ADMIN") {
  const login = kind === "ADMIN" ? "synthetic-operator" : "synthetic@example.test";
  const name = await screen.findByLabelText(kind === "ADMIN" ? "관리자 로그인명" : "이메일 주소");
  fireEvent.change(name, { target: { value: login } });
  expect(name).toHaveValue(login);
  const password = screen.getByLabelText("비밀번호", { exact: true });
  fireEvent.change(password, { target: { value: "synthetic test password 1234" } });
  expect(password).toHaveValue("synthetic test password 1234");
  expect(name).toHaveValue(login);
  fireEvent.click(screen.getByRole("button", { name: "로그인" }));
}
async function expectHome(kind: "USER" | "ADMIN") {
  await screen.findByRole("heading", { name: homes[kind].title });
  expect(window.location.pathname + window.location.search).toBe(homes[kind].path);
  expect(screen.getByRole("button", { name: "로그아웃" })).toBeVisible();
}

it("keeps credentials autofilled on the first form commit instead of clearing them after paint", async () => {
  const login = vi.fn(async () => {});
  function AutofilledLogin() {
    useLayoutEffect(() => {
      fireEvent.change(screen.getByLabelText("이메일 주소"), { target: { value: "synthetic-first@example.test" } });
      fireEvent.change(screen.getByLabelText("비밀번호", { exact: true }), { target: { value: "synthetic first password 1234" } });
    }, []);
    return <LoginPage service />;
  }
  await act(async () => {
    render(<MemoryRouter><ServiceSessionContext.Provider value={{ status: "guest", identity: null, generation: 1,
      login, logout: async () => {}, refresh: async () => {} }}><ThemeProvider><AutofilledLogin /></ThemeProvider></ServiceSessionContext.Provider></MemoryRouter>);
  });
  expect(screen.getByLabelText("이메일 주소")).toHaveValue("synthetic-first@example.test");
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveValue("synthetic first password 1234");
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "로그인" })));
  expect(login).toHaveBeenCalledExactlyOnceWith("synthetic-first@example.test", "synthetic first password 1234", false);
});

it.each(["USER", "ADMIN"] as const)("sends a successful %s login to its realm home when no return path exists", async kind => {
  vi.mocked(serviceApi.login).mockResolvedValue(identity(kind));
  open(kind === "ADMIN" ? "/admin/login" : "/login");
  await submit(kind);
  await expectHome(kind);
  expect(serviceApi.login).toHaveBeenCalledWith(kind === "ADMIN" ? "synthetic-operator" : "synthetic@example.test", "synthetic test password 1234", kind === "ADMIN");
});

it.each([
  ["USER", "/login"], ["USER", "/signup"],
  ["ADMIN", "/admin/login"], ["ADMIN", "/signup"],
] as const)("keeps same-realm and signup redirects for the existing %s identity on %s", async (kind, path) => {
  vi.mocked(serviceApi.me).mockResolvedValue(identity(kind));
  open(path);
  await expectHome(kind);
  expect(serviceApi.login).not.toHaveBeenCalled();
  expect(serviceApi.logout).not.toHaveBeenCalled();
});

function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

it.each([
  ["USER", "/admin/login", "관리자 로그인으로 전환", "관리자 로그인명"],
  ["ADMIN", "/login", "일반 회원 로그인으로 전환", "이메일 주소"],
] as const)("requires an explicit session change before the opposite login for %s", async (kind, path, title, label) => {
  vi.mocked(serviceApi.me).mockResolvedValue(identity(kind));
  open(path);
  expect(await screen.findByRole("heading", { name: title })).toBeVisible();
  expect(screen.queryByLabelText(label)).toBeNull();
  expect(serviceApi.logout).not.toHaveBeenCalled(); expect(serviceApi.login).not.toHaveBeenCalled();
  expect(window.location.pathname).toBe(path);
  fireEvent.click(screen.getByRole("button", { name: "현재 계정으로 계속하기" }));
  await expectHome(kind);
  expect(serviceApi.logout).not.toHaveBeenCalled();
});

it.each([
  ["USER", "ADMIN", "/admin/login", "/review-insights?appId=570&days=7&snapshotId=44444444-4444-4444-8444-444444444444"],
  ["ADMIN", "USER", "/login", "/market-insights?profile=recent-core-tags-7d-compare-v1&tagId=701&runId=3&days=7"],
] as const)("awaits the %s logout before the %s form and preserves the complete analysis return path", async (current, target, path, from) => {
  vi.mocked(serviceApi.me).mockResolvedValue(identity(current));
  vi.mocked(serviceApi.login).mockResolvedValue(identity(target));
  const logout = deferred<void>(); vi.mocked(serviceApi.logout).mockReturnValue(logout.promise);
  open(path, from);
  const button = await screen.findByRole("button", { name: target === "ADMIN" ? "로그아웃 후 관리자 로그인" : "로그아웃 후 일반 회원 로그인" });
  fireEvent.click(button); fireEvent.click(button);
  await waitFor(() => expect(serviceApi.logout).toHaveBeenCalledOnce());
  expect(button).toBeDisabled(); expect(screen.queryByLabelText("비밀번호", { exact: true })).toBeNull();
  expect(window.location.pathname).toBe(path); expect(serviceApi.login).not.toHaveBeenCalled();
  await act(async () => { logout.resolve(undefined); await logout.promise; });
  expect(await screen.findByLabelText("비밀번호", { exact: true })).toHaveValue("");
  await submit(target);
  await waitFor(() => expect(window.location.pathname + window.location.search).toBe(from));
  expect(serviceApi.logout).toHaveBeenCalledOnce(); expect(serviceApi.login).toHaveBeenCalledOnce();
  expect(serviceApi.login).toHaveBeenCalledWith(target === "ADMIN" ? "synthetic-operator" : "synthetic@example.test", "synthetic test password 1234", target === "ADMIN");
});

it("keeps a failed logout on the gate until a session recheck confirms guest", async () => {
  const checked = deferred<Identity>();
  vi.mocked(serviceApi.me).mockResolvedValueOnce(member).mockReturnValueOnce(checked.promise);
  vi.mocked(serviceApi.logout).mockRejectedValue(new Error("synthetic private transport failure"));
  open("/admin/login", "/review-insights?appId=570&days=7");
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃 후 관리자 로그인" }));
  await waitFor(() => expect(serviceApi.me).toHaveBeenCalledTimes(2));
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull();
  await act(async () => { checked.resolve(member); await checked.promise; });
  expect(await screen.findByRole("alert")).toHaveTextContent("세션을 다시 확인");
  expect(screen.queryByText(/synthetic private/)).toBeNull();
  expect(window.location.pathname).toBe("/admin/login");
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull();
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  fireEvent.click(screen.getByRole("button", { name: "세션 다시 확인" }));
  expect(await screen.findByLabelText("관리자 로그인명")).toHaveValue("");
  expect(serviceApi.login).not.toHaveBeenCalled(); expect(serviceApi.logout).toHaveBeenCalledOnce();
});

it("keeps target credentials hidden when logout and its session recheck are unavailable", async () => {
  vi.mocked(serviceApi.me).mockResolvedValueOnce(member).mockRejectedValue(new ApiError(503, "SESSION_UNAVAILABLE"));
  vi.mocked(serviceApi.logout).mockRejectedValue(new Error("synthetic ambiguous logout"));
  open("/admin/login");
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃 후 관리자 로그인" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "세션 다시 확인" })).toBeEnabled());
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull();
  expect(screen.queryByLabelText("비밀번호", { exact: true })).toBeNull();
  expect(window.location.pathname).toBe("/admin/login");
  expect(screen.getByRole("link", { name: "로그인 없이 게임 목록 보기" })).toHaveAttribute("href", "/games");
  expect(serviceApi.logout).toHaveBeenCalledOnce(); expect(serviceApi.login).not.toHaveBeenCalled();
});

it("preserves only approved list and market return context through real administrator reauthentication", async () => {
  vi.mocked(serviceApi.me).mockResolvedValue(member);
  vi.mocked(serviceApi.login).mockResolvedValue(admin);
  const safe = {
    returnTo: "/games?q=Arena&days=7&page=2",
    searchContextId: "33333333-3333-4333-8333-333333333333",
    resultPosition: 3,
    marketProfile: "recent-core-tags-7d-compare-v1",
    marketTagId: 701,
    marketRunId: "3",
    marketAppId: 570,
  };
  const from = "/review-insights?appId=570&days=7&snapshotId=44444444-4444-4444-8444-444444444444";
  open("/admin/login", from, { ...safe, password: "synthetic-must-not-carry", nested: { returnTo: "/admin" } });
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃 후 관리자 로그인" }));
  await submit("ADMIN");
  await waitFor(() => expect(window.location.pathname + window.location.search).toBe(from));
  expect(window.history.state.usr).toEqual(safe);
  expect(JSON.stringify(window.history.state.usr)).not.toContain("synthetic-must-not-carry");
});

it("shows no opposite-realm form before the initial identity is known", async () => {
  const checked = deferred<Identity>(); vi.mocked(serviceApi.me).mockReturnValue(checked.promise);
  open("/admin/login");
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull();
  await act(async () => { checked.resolve(member); await checked.promise; });
  expect(await screen.findByRole("heading", { name: "관리자 로그인으로 전환" })).toBeVisible();
  expect(screen.queryByLabelText("비밀번호", { exact: true })).toBeNull();
  expect(serviceApi.logout).not.toHaveBeenCalled();
});

it.each([
  ["/login", "이메일 주소"], ["/admin/login", "관리자 로그인명"],
] as const)("keeps %s credentials hidden after an initial 503 until guest is confirmed", async (path, label) => {
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(503, "SESSION_UNAVAILABLE"));
  open(path);
  const retry = await screen.findByRole("button", { name: "세션 다시 확인" });
  expect(screen.queryByLabelText(label)).toBeNull();
  expect(screen.queryByLabelText("비밀번호", { exact: true })).toBeNull();
  expect(screen.getByRole("link", { name: "로그인 없이 게임 목록 보기" })).toHaveAttribute("href", "/games");
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  fireEvent.click(retry);
  expect(await screen.findByLabelText(label)).toHaveValue("");
  expect(window.location.pathname).toBe(path);
  expect(serviceApi.logout).not.toHaveBeenCalled(); expect(serviceApi.login).not.toHaveBeenCalled();
});

it.each([
  ["/admin/login", member, "관리자 로그인으로 전환", "관리자 로그인명"],
  ["/login", admin, "일반 회원 로그인으로 전환", "이메일 주소"],
] as const)("requires the explicit realm gate when %s recovers from 503 to the opposite identity", async (path, current, title, label) => {
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(503, "SESSION_UNAVAILABLE"));
  open(path);
  const retry = await screen.findByRole("button", { name: "세션 다시 확인" });
  expect(screen.queryByLabelText("비밀번호", { exact: true })).toBeNull();
  vi.mocked(serviceApi.me).mockResolvedValue(current);
  fireEvent.click(retry);
  expect(await screen.findByRole("heading", { name: title })).toBeVisible();
  expect(screen.queryByLabelText(label)).toBeNull();
  expect(window.location.pathname).toBe(path);
  expect(serviceApi.logout).not.toHaveBeenCalled(); expect(serviceApi.login).not.toHaveBeenCalled();
});

it("ignores logout completion after leaving the realm gate", async () => {
  vi.mocked(serviceApi.me).mockResolvedValue(member);
  const logout = deferred<void>(); vi.mocked(serviceApi.logout).mockReturnValue(logout.promise);
  open("/admin/login");
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃 후 관리자 로그인" }));
  act(() => { window.history.pushState({}, "", "/games"); window.dispatchEvent(new PopStateEvent("popstate")); });
  expect(await screen.findByRole("heading", { name: "관측 게임 탐색" })).toBeVisible();
  await act(async () => { logout.resolve(undefined); await logout.promise; });
  expect(window.location.pathname).toBe("/games");
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull(); expect(serviceApi.login).not.toHaveBeenCalled();
});

it("remounts the login realm when browser navigation changes routes during logout", async () => {
  vi.mocked(serviceApi.me).mockResolvedValue(member);
  const logout = deferred<void>(); vi.mocked(serviceApi.logout).mockReturnValue(logout.promise);
  open("/admin/login");
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃 후 관리자 로그인" }));
  act(() => { window.history.pushState({}, "", "/login"); window.dispatchEvent(new PopStateEvent("popstate")); });
  expect(screen.queryByRole("heading", { name: "일반 회원 로그인으로 전환" })).toBeNull();
  expect(screen.queryByLabelText("비밀번호", { exact: true })).toBeNull();
  await act(async () => { logout.resolve(undefined); await logout.promise; });
  expect(await screen.findByLabelText("이메일 주소")).toHaveValue("");
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveValue("");
  expect(window.location.pathname).toBe("/login"); expect(serviceApi.login).not.toHaveBeenCalled();
});

it("does not mistake a superseded logout for guest confirmation after a cross-tab change", async () => {
  vi.mocked(serviceApi.me).mockResolvedValueOnce(member);
  const logout = deferred<void>(), checked = deferred<Identity>();
  vi.mocked(serviceApi.logout).mockReturnValue(logout.promise);
  vi.mocked(serviceApi.me).mockReturnValueOnce(checked.promise);
  open("/admin/login");
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃 후 관리자 로그인" }));
  act(() => window.dispatchEvent(new Event("youtopia-session-changed")));
  await act(async () => { logout.resolve(undefined); await logout.promise; });
  await waitFor(() => expect(serviceApi.me).toHaveBeenCalledTimes(2));
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull();
  await act(async () => { checked.resolve({ ...member, id: "cross-tab-user" }); await checked.promise; });
  expect(await screen.findByRole("heading", { name: "관리자 로그인으로 전환" })).toBeVisible();
  expect(screen.queryByLabelText("관리자 로그인명")).toBeNull();
  expect(window.location.pathname).toBe("/admin/login"); expect(serviceApi.login).not.toHaveBeenCalled();
});

it.each(["/settings", "/admin/users"])("offers a public escape from %s when session verification is unavailable", async path => {
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(503, "SESSION_UNAVAILABLE"));
  open(path);
  const escape = await screen.findByRole("link", { name: "게임 목록으로 돌아가기" });
  expect(screen.queryByRole("heading", { name: "관리자 · 회원 조회" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "내 계정 · 설정" })).toBeNull();
  fireEvent.click(escape);
  expect(await screen.findByRole("heading", { name: "관측 게임 탐색" })).toBeVisible();
  expect(window.location.pathname).toBe("/games");
});

it.each([
  ["USER", "/games?q=Arena&days=7&page=2", "관측 게임 탐색"],
  ["USER", "/games/steam:570/youtube?days=7", "Synthetic Arena · YouTube"],
  ["USER", "/settings", "내 계정 · 설정"],
  ["ADMIN", "/admin/users?page=2", "관리자 · 회원 조회"],
  ["ADMIN", "/admin/members/11111111-1111-4111-8111-111111111111", "관리자 · 회원 상세"],
  ["ADMIN", "/admin/analytics?days=7", "관리자 · 서비스 이용 현황"],
  ["ADMIN", "/games?days=7", "관측 게임 탐색"],
] as const)("retains the allowed %s destination %s including its query", async (kind, from, title) => {
  vi.mocked(serviceApi.me).mockResolvedValue(identity(kind));
  open(kind === "ADMIN" ? "/admin/login" : "/login", from);
  await screen.findByRole("heading", { name: title });
  expect(window.location.pathname + window.location.search).toBe(from);
});

it.each([
  ["USER", "/admin"], ["USER", "/admin/users?page=2"], ["USER", "/%61dmin/users"],
  ["ADMIN", "/settings"], ["USER", "https://example.invalid/games"], ["ADMIN", "//example.invalid/admin"],
  ["USER", "/games/../admin"], ["USER", "/games/%2e%2e/admin"], ["ADMIN", "/admin/users/../../settings"],
  ["USER", "/games\\..\\admin"], ["USER", "/charts/unknown"], ["ADMIN", "/admin/login"],
  ["USER", "javascript:alert(1)"], ["ADMIN", { pathname: "/admin/users" }],
] as const)("rejects unsafe, unregistered or cross-realm %s return state %j", async (kind, from) => {
  vi.mocked(serviceApi.me).mockResolvedValue(identity(kind));
  open(kind === "ADMIN" ? "/admin/login" : "/login", from);
  await expectHome(kind);
});

it("keeps the protected USER return path after an actual login submission", async () => {
  open("/settings");
  await submit("USER");
  await screen.findByRole("heading", { name: "내 계정 · 설정" });
  expect(window.location.pathname).toBe("/settings");
});

it("does not redirect a rejected login or failed session confirmation to a successful home", async () => {
  vi.mocked(serviceApi.login).mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  open("/login");
  const password = await screen.findByLabelText("비밀번호", { exact: true });
  await submit("USER");
  await waitFor(() => expect(serviceApi.login).toHaveBeenCalled());
  expect(await screen.findByText("로그인 정보 또는 세션을 확인해 주세요.")).toBeVisible();
  expect(screen.getByLabelText("비밀번호", { exact: true })).toBe(password);
  expect(window.location.pathname).toBe("/login");
  expect(screen.queryByRole("heading", { name: "게임 활동 현황" })).toBeNull();
});
