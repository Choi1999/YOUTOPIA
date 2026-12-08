import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { ThemeProvider } from "../theme/ThemeProvider";
import { ApiError } from "./api";
import { MarketInsightsPage } from "./MarketInsightsPage";
import { ReviewInsightsPage } from "./ReviewInsightsPage";
import { ServiceSessionContext } from "./SessionProvider";
import { marketReturnHref, navigationState, reviewHref, reviewNavigationState } from "./insightNavigation";
import { marketInsightsApi, type MarketSelection, type MarketView } from "./marketInsightsApi";
import { reviewInsightsApi, type ReviewInsightView } from "./reviewInsightsApi";

const snapshot = "12345678-1234-4234-8234-123456789abc";
const run = "9007199254740993";
const stamp = "2026-12-07T00:00:00Z";
const listState = { returnTo: "/games?source=steam&page=3&q=synthetic", searchContextId: snapshot, resultPosition: 21 };
const marketState = { ...listState, marketProfile: "fixed-7d", marketTagId: 100, marketRunId: run, marketAppId: 1 };
const guest = { status: "guest" as const, identity: null, generation: 1, refresh: vi.fn(), login: vi.fn(), logout: vi.fn() };

function review(appId = 1, days = 30): ReviewInsightView {
  return { state: "NO_DATA", appId, gameName: "합성 게임", snapshotId: snapshot, contextDigest: "a".repeat(64), days,
    asOf: stamp, window: { from: "2026-11-07T00:00:00Z", to: stamp }, genres: [], language: "korean",
    qualityStatus: "EXPERIMENTAL", modelVersion: "b".repeat(64), taxonomyVersion: "v0.6",
    counts: { collected: 0, analyzed: 0, labeled: 0, noAspectPredicted: 0, failed: 0, abstained: 0 },
    aspects: [], metrics: [], evidence: [], limitations: [], message: "합성 빈 분석 자료" };
}
function market(selection: MarketSelection, days = 7): MarketView {
  const benchmarks = [{ appId: 1, gameName: "합성 비교 게임", alignedSlots: 1, pairedSlots: 0, metrics: [] }];
  return { state: "READY", profile: selection.profile, tagId: selection.tagId, tagName: "합성 태그", runId: selection.runId ?? run,
    windowDays: days, slotSeconds: 3600, window: { from: "2026-11-30T00:00:00Z", to: stamp, previousFrom: null },
    asOf: stamp, membershipCapturedAt: stamp, population: "SYNTHETIC", calculationVersion: "synthetic-v1",
    minGameCoverage: "0.8", minCompleteSlotCoverage: "0.8",
    coverage: { targetGames: 1, eligibleGames: 1, excludedGames: 0, expectedSlots: 1, completeSlots: 1, completeSlotCoverage: "1", pairedSlots: 0, pairedSlotCoverage: "0" },
    comparisonState: "NOT_REQUESTED", metrics: [], benchmarks, selectedAppId: selection.appId ?? null,
    selectedGame: selection.appId === 1 ? benchmarks[0] : null, limitations: [], contextDigest: "c".repeat(64) };
}
function LocationProbe() {
  const location = useLocation();
  return <output data-testid="route">{JSON.stringify({ path: location.pathname + location.search, state: location.state })}</output>;
}
function ObservationProbe() {
  const location = useLocation();
  const appId = Number(location.pathname.match(/steam:(\d+)/)![1]);
  const days = new URLSearchParams(location.search).get("days") === "7" ? 7 : 30;
  return <><h1>합성 게임 관측</h1><Link to={reviewHref(appId, days, location.state)} state={location.state}>합성 리뷰로 돌아가기</Link></>;
}
function go(path: string, state: unknown = listState) {
  return render(<ServiceSessionContext.Provider value={guest}><ThemeProvider>
    <MemoryRouter initialEntries={[{ pathname: path.split("?")[0], search: path.includes("?") ? "?" + path.split("?")[1] : "", state }]}>
      <LocationProbe />
      <Routes>
        <Route path="/review-insights" element={<ReviewInsightsPage />} />
        <Route path="/market-insights" element={<MarketInsightsPage />} />
        <Route path="/games/*" element={<ObservationProbe />} />
        <Route path="/admin/login" element={<h1>합성 로그인</h1>} />
      </Routes>
    </MemoryRouter>
  </ThemeProvider></ServiceSessionContext.Provider>);
}
function route() { return JSON.parse(screen.getByTestId("route").textContent!); }
beforeEach(() => {
  vi.spyOn(reviewInsightsApi, "games").mockResolvedValue({ state: "READY", games: [1, 2].map(appId => ({ appId, name: "합성 게임 " + appId, genres: [], snapshotId: snapshot, asOf: stamp, reviewCount: 0, qualityStatus: "EXPERIMENTAL" })), genres: [], message: "합성 목록" });
  vi.spyOn(reviewInsightsApi, "view").mockImplementation(async (appId, days) => review(appId, days));
  vi.spyOn(reviewInsightsApi, "context");
  vi.spyOn(reviewInsightsApi, "answer");
  vi.spyOn(marketInsightsApi, "scopes").mockResolvedValue({ state: "AVAILABLE", scopes: [{ profile: "fixed-7d", tagId: 100, tagName: "합성 태그", sourceLanguage: "korean", runId: run, windowDays: 7, asOf: stamp, state: "READY" }], message: "합성 집계 목록" });
  vi.spyOn(marketInsightsApi, "view").mockImplementation(async selection => market(selection));
  vi.spyOn(marketInsightsApi, "context");
  vi.spyOn(marketInsightsApi, "answer");
});
afterEach(() => vi.restoreAllMocks());

it("retains only bounded flat list and exact fixed-run context", () => {
  expect(navigationState({ ...marketState, nested: { state: marketState }, token: "private" })).toEqual(marketState);
  expect(marketReturnHref(marketState, 1)).toBe("/market-insights?profile=fixed-7d&tagId=100&runId=" + run + "&appId=1");
  expect(marketReturnHref(marketState, 2)).toBeNull();
  for (const returnTo of ["//example.invalid/games", "/games/../admin", "/games\\admin", "/dashboard\n?x=1", "https://example.invalid/games"]) expect(navigationState({ returnTo, searchContextId: snapshot, resultPosition: 1 })).toEqual({});
  expect(navigationState({ ...marketState, marketRunId: "9223372036854775808" })).toEqual(listState);
  expect(navigationState({ marketProfile: "fixed-7d", marketTagId: 100 })).toEqual({});
});

it("pins a review snapshot only to its matching game and clears the tuple for explicit latest navigation", () => {
  const state = reviewNavigationState(marketState, 1, snapshot);
  expect(state).toEqual({ ...marketState, reviewAppId: 1, reviewSnapshotId: snapshot });
  expect(reviewHref(1, 7, state)).toBe("/review-insights?appId=1&days=7&snapshotId=" + snapshot);
  expect(reviewHref(1, 30, state)).toBe("/review-insights?appId=1&days=30&snapshotId=" + snapshot);
  expect(reviewHref(2, 7, state)).toBe("/review-insights?appId=2&days=7");
  expect(reviewNavigationState(state, 1)).toEqual(marketState);
  expect(reviewNavigationState(state, 2, "invalid-snapshot")).toEqual(marketState);
  expect(navigationState({ reviewAppId: 1 })).toEqual({});
  expect(navigationState({ reviewSnapshotId: snapshot })).toEqual({});
  expect(navigationState({ reviewAppId: 0, reviewSnapshotId: snapshot })).toEqual({});
});

it.each(["이 게임 관측 정보", "Steam 관측", "YouTube 관측"])("preserves an explicit archived snapshot through %s and back", async label => {
  go("/review-insights?appId=1&days=7&snapshotId=" + snapshot);
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenCalledWith(1, 7, snapshot, expect.any(AbortSignal)));
  fireEvent.click(screen.getByRole("link", { name: label }));
  expect(route().state).toEqual({ ...listState, reviewAppId: 1, reviewSnapshotId: snapshot });
  expect(screen.getByRole("link", { name: "합성 리뷰로 돌아가기" })).toHaveAttribute("href", "/review-insights?appId=1&days=7&snapshotId=" + snapshot);
  fireEvent.click(screen.getByRole("link", { name: "합성 리뷰로 돌아가기" }));
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenLastCalledWith(1, 7, snapshot, expect.any(AbortSignal)));
  expect(new URLSearchParams(route().path.split("?")[1]).get("snapshotId")).toBe(snapshot);
});

it("does not resurrect an archived snapshot after the user explicitly selects latest", async () => {
  go("/review-insights?appId=1&days=7&snapshotId=" + snapshot, reviewNavigationState(listState, 1, snapshot));
  fireEvent.click(await screen.findByRole("button", { name: "최신 분석 자료 보기" }));
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenLastCalledWith(1, 7, undefined, expect.any(AbortSignal)));
  expect(route().state).toEqual(listState);
  fireEvent.click(screen.getByRole("link", { name: "Steam 관측" }));
  expect(route().state).toEqual(listState);
  expect(screen.getByRole("link", { name: "합성 리뷰로 돌아가기" })).toHaveAttribute("href", "/review-insights?appId=1&days=7");
});

it("changes the review period inside the same archived snapshot and preserves list return state", async () => {
  go("/review-insights?appId=1&days=30&snapshotId=" + snapshot + "&genre=UNKNOWN");
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText("리뷰 분석 기간"), { target: { value: "7" } });
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenLastCalledWith(1, 7, snapshot, expect.any(AbortSignal)));
  expect(new URLSearchParams(route().path.split("?")[1]).get("snapshotId")).toBe(snapshot);
  expect(route().state).toEqual(listState);
  expect(screen.getByRole("link", { name: "이 게임 관측 정보" })).toHaveAttribute("href", "/games/steam:1?days=7");
});

it("requires an explicit supported review period rather than silently mapping three days to thirty", async () => {
  go("/review-insights?appId=1&days=3&snapshotId=" + snapshot);
  expect(await screen.findByText(/리뷰 분석은 7일 또는 30일을 지원/)).toBeVisible();
  await screen.findByRole("option", { name: "합성 게임 1" });
  expect(reviewInsightsApi.view).not.toHaveBeenCalled();
  expect(screen.queryByRole("link", { name: "이 게임 관측 정보" })).toBeNull();
  fireEvent.change(screen.getByLabelText("리뷰 분석 기간"), { target: { value: "7" } });
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenCalledWith(1, 7, snapshot, expect.any(AbortSignal)));
});

it("offers contextual observation and list links even when review storage is unconfigured", async () => {
  vi.mocked(reviewInsightsApi.games).mockResolvedValue({ state: "NOT_CONFIGURED", games: [], genres: [], message: "합성 미연결 상태" });
  go("/review-insights?appId=1&days=7");
  await screen.findByRole("heading", { name: "리뷰 분석 자료가 아직 연결되지 않았습니다." });
  expect(screen.getByRole("link", { name: "게임 목록으로" })).toHaveAttribute("href", listState.returnTo);
  expect(screen.getByRole("link", { name: "Steam 관측" })).toHaveAttribute("href", "/games/steam:1/steam?days=7");
  expect(screen.getByRole("link", { name: "YouTube 관측" })).toHaveAttribute("href", "/games/steam:1/youtube?days=7");
  fireEvent.click(screen.getByRole("link", { name: "이 게임 관측 정보" }));
  expect(route()).toEqual({ path: "/games/steam:1?days=7", state: listState });
  expect(reviewInsightsApi.view).not.toHaveBeenCalled();
  expect(reviewInsightsApi.context).not.toHaveBeenCalled();
  expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});

it("offers explicit seven and thirty day choices for a three-day market run and returns to that exact run", async () => {
  vi.mocked(marketInsightsApi.view).mockImplementation(async selection => market(selection, 3));
  go("/market-insights?profile=fixed-7d&tagId=100&runId=" + run + "&appId=1");
  await screen.findByRole("heading", { name: "합성 태그 · 3일 고정 관측" });
  fireEvent.click(screen.getByText("집계 자료 자세히", { selector: "summary" }));
  expect(screen.getByText(/이 3일 고정 집계와 제공 기간이 다릅니다/)).toBeVisible();
  expect(screen.getByRole("link", { name: "7일 리뷰 분석 확인" })).toHaveAttribute("href", "/review-insights?appId=1&days=7");
  expect(screen.getByRole("link", { name: "30일 리뷰 분석 확인" })).toHaveAttribute("href", "/review-insights?appId=1&days=30");
  expect(screen.getByRole("link", { name: "7일 게임 관측" })).toHaveAttribute("href", "/games/steam:1?days=7");
  fireEvent.click(screen.getByRole("link", { name: "7일 리뷰 분석 확인" }));
  expect(route().state).toEqual(marketState);
  const back = await screen.findByRole("link", { name: "이전 태그 집계로 돌아가기" });
  expect(back).toHaveAttribute("href", "/market-insights?profile=fixed-7d&tagId=100&runId=" + run + "&appId=1");
  fireEvent.click(back);
  await waitFor(() => expect(marketInsightsApi.view).toHaveBeenLastCalledWith({ profile: "fixed-7d", tagId: 100, runId: run, appId: 1 }, expect.any(AbortSignal)));
  expect(marketInsightsApi.context).not.toHaveBeenCalled();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});

it("preserves the seven-day observation period and fixed market provenance on benchmark links", async () => {
  go("/market-insights?profile=fixed-7d&tagId=100&runId=" + run);
  const link = await screen.findByRole("link", { name: "합성 비교 게임" });
  expect(link).toHaveAttribute("href", "/games/steam:1?days=7");
  fireEvent.click(link);
  expect(route().state).toEqual(marketState);
});

it("recovers a missing selected game by removing only that game from the fixed run", async () => {
  vi.mocked(marketInsightsApi.view).mockImplementation(async selection => {
    if (selection.appId) throw new ApiError(404, "MARKET_BENCHMARK_NOT_FOUND");
    return market(selection);
  });
  go("/market-insights?profile=fixed-7d&tagId=100&runId=" + run + "&appId=2");
  fireEvent.click(await screen.findByRole("button", { name: "이 고정 집계의 게임군 전체 보기" }));
  await waitFor(() => expect(marketInsightsApi.view).toHaveBeenLastCalledWith({ profile: "fixed-7d", tagId: 100, runId: run }, expect.any(AbortSignal)));
  const query = new URLSearchParams(route().path.split("?")[1]);
  expect(query.get("runId")).toBe(run);
  expect(query.has("appId")).toBe(false);
  expect(route().state).toEqual(listState);
});

it("drops an old game's market return scope when a different review game is selected", async () => {
  go("/review-insights?appId=1&days=7&snapshotId=" + snapshot, marketState);
  await screen.findByRole("option", { name: "합성 게임 2" });
  expect(screen.getByRole("link", { name: "이전 태그 집계로 돌아가기" })).toBeVisible();
  fireEvent.change(screen.getByLabelText("리뷰 분석 게임"), { target: { value: "2" } });
  await waitFor(() => expect(reviewInsightsApi.view).toHaveBeenLastCalledWith(2, 7, undefined, expect.any(AbortSignal)));
  expect(route().state).toEqual(listState);
  expect(screen.queryByRole("link", { name: "이전 태그 집계로 돌아가기" })).toBeNull();
  expect(screen.getByRole("link", { name: "태그별 CCU 집계 살펴보기" })).toHaveAttribute("href", "/market-insights");
});

it("retains the selected game when requesting the latest publication", async () => {
  go("/market-insights?profile=fixed-7d&tagId=100&runId=" + run + "&appId=1");
  await screen.findByRole("heading", { name: "합성 태그 · 7일 고정 관측" });
  fireEvent.click(screen.getByRole("button", { name: "최신 게시 자료 확인" }));
  await waitFor(() => expect(new URLSearchParams(route().path.split("?")[1]).has("runId")).toBe(false));
  expect(new URLSearchParams(route().path.split("?")[1]).get("appId")).toBe("1");
  await waitFor(() => expect(within(screen.getByLabelText("비교 게임")).getByRole("option", { name: "합성 비교 게임" })).toBeVisible());
});
