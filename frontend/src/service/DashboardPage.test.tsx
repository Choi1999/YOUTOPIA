import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ThemeProvider } from "../theme/ThemeProvider";
import { DashboardPage } from "./DashboardPage";
import { ServiceSessionContext } from "./SessionProvider";
import { ApiError, serviceApi, type Listing } from "./api";
import { marketInsightsApi, validateMarketView, type MarketScope, type MarketView } from "./marketInsightsApi";
import { reviewInsightsApi, type InsightGameList } from "./reviewInsightsApi";
import { reviewActivityApi } from "./reviewActivityApi";

const stamp = "2026-11-30T00:00:00Z";
const run = "9007199254740993";
const snapshot = "11111111-1111-4111-8111-111111111111";
function listing(total = 458): Listing {
  return { content: [], page: { number: 0, size: 1, totalElements: total, totalPages: total },
    asOf: stamp, dataStatus: total ? "AVAILABLE" : "EMPTY", freshness: "UNASSESSED" };
}
function reviews(): InsightGameList {
  return { state: "READY", message: "합성 자료", genres: [], games: [
    { appId: 570, name: "합성 협동 게임", genres: [], snapshotId: snapshot, asOf: stamp, reviewCount: 900, qualityStatus: "EXPERIMENTAL" },
    { appId: 730, name: "합성 전략 게임", genres: [], snapshotId: "22222222-2222-4222-8222-222222222222", asOf: "2026-11-29T00:00:00Z", reviewCount: 700, qualityStatus: "EXPERIMENTAL" },
  ] };
}
function scope(changes: Partial<MarketScope> = {}): MarketScope {
  return { profile: "recent-7d-v1", tagId: 701, tagName: "합성 스포츠", sourceLanguage: "korean", runId: run, windowDays: 7, asOf: stamp, state: "READY", ...changes };
}
function view(selected: MarketScope = scope(), mean = "100.125"): MarketView {
  const slots = selected.windowDays * 24;
  const from = new Date(Date.parse(selected.asOf) - selected.windowDays * 86400000).toISOString();
  const previousFrom = new Date(Date.parse(from) - selected.windowDays * 86400000).toISOString();
  return { ...selected, state: "READY", slotSeconds: 3600,
    window: { from, to: selected.asOf, previousFrom },
    membershipCapturedAt: selected.asOf, population: "CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM", calculationVersion: "tag-ccu-exact-slots-v1",
    minGameCoverage: "0.8", minCompleteSlotCoverage: "0.8",
    coverage: { targetGames: 3, eligibleGames: 2, excludedGames: 1, expectedSlots: slots, completeSlots: slots, completeSlotCoverage: "1", pairedSlots: slots, pairedSlotCoverage: "1" },
    comparisonState: "READY", metrics: [{ id: "ccu.meanTotal", label: "공통 시점 평균 합산 CCU", value: mean, unit: "명", denominator: String(slots), state: "AVAILABLE", reason: null }],
    benchmarks: [570, 730].map(appId => ({ appId, gameName: "합성 게임 " + appId, alignedSlots: slots, pairedSlots: slots, metrics: [] })),
    selectedAppId: null, selectedGame: null, limitations: [], contextDigest: "a".repeat(64) };
}
function Wrapper({ generation = 1 }: { generation?: number }) {
  return <MemoryRouter><ServiceSessionContext.Provider value={{ status: "guest", identity: null, generation,
    refresh: async () => {}, login: async () => {}, logout: async () => {} }}>
    <ThemeProvider><DashboardPage /></ThemeProvider>
  </ServiceSessionContext.Provider></MemoryRouter>;
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
beforeEach(() => {
  vi.spyOn(serviceApi, "games").mockResolvedValue(listing());
  vi.spyOn(serviceApi, "request").mockRejectedValue(new Error("unexpected synthetic request"));
  vi.spyOn(reviewInsightsApi, "games").mockResolvedValue(reviews());
  vi.spyOn(marketInsightsApi, "scopes").mockResolvedValue({ state: "AVAILABLE", message: "합성 게시 범위", scopes: [scope()] });
  vi.spyOn(marketInsightsApi, "view").mockImplementation(async selection => view(scope({ ...selection, runId: selection.runId ?? run })));
  for (const name of ["status", "context", "answer", "view"] as const) vi.spyOn(reviewInsightsApi, name);
  for (const name of ["status", "context", "answer"] as const) vi.spyOn(marketInsightsApi, name);
  vi.spyOn(reviewActivityApi, "view");
});
afterEach(() => { vi.restoreAllMocks(); });

it("shows known catalog counts and one pinned EDA scope without fabricating global review or CCU totals", async () => {
  const scopes = [scope(), scope({ tagId: 100, tagName: "합성 PvE" }),
    scope({ profile: "recent-1d-v1", runId: "3", windowDays: 1, asOf: "2026-11-29T00:00:00Z" })];
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "AVAILABLE", message: "합성 게시 범위", scopes });
  render(<Wrapper />);
  expect(await within(screen.getByRole("article", { name: "카탈로그 등록 게임" })).findByText("458개")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "리뷰 분석 게시 게임" })).getByText("2개")).toBeVisible();
  const market = screen.getByRole("article", { name: "태그 집계 게시 범위" });
  expect(within(market).getByText("3개")).toBeVisible();
  for (const title of ["서로 다른 Steam 태그", "집계 설정", "목록 내 고정 실행"]) {
    expect(within(market).getByText(title).nextElementSibling).toHaveTextContent("2개");
  }
  expect(await screen.findByText("100.125명")).toBeVisible();
  expect(screen.queryByText("1,600개")).toBeNull();
  expect(screen.queryByText("200.25명")).toBeNull();
  expect(screen.getByText(/달력 주간·실시간 값·Steam 전체 시장 지표가 아닙니다/)).toBeVisible();
  expect(serviceApi.games).toHaveBeenCalledOnce();
  expect(vi.mocked(serviceApi.games).mock.calls[0][0].toString()).toBe("page=0&size=1");
  expect(marketInsightsApi.view).toHaveBeenCalledOnce();
  for (const name of ["status", "context", "answer", "view"] as const) expect(reviewInsightsApi[name]).not.toHaveBeenCalled();
  for (const name of ["status", "context", "answer"] as const) expect(marketInsightsApi[name]).not.toHaveBeenCalled();
  expect(reviewActivityApi.view).not.toHaveBeenCalled(); expect(serviceApi.request).not.toHaveBeenCalled();
});

it("selects the newest available asOf regardless of catalog order and shows its actual window and large run ID", async () => {
  const newest = scope({ profile: "recent-1d-v1", tagId: 100, runId: run, windowDays: 1, asOf: "2026-12-01T00:00:00Z" });
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "AVAILABLE", message: "합성 게시 범위", scopes: [
    scope({ asOf: "2026-11-28T00:00:00Z" }), newest,
    scope({ profile: "no-games", tagId: 300, runId: "7", asOf: "2026-12-02T00:00:00Z", state: "NO_ELIGIBLE_GAMES" }),
  ] });
  vi.mocked(marketInsightsApi.view).mockResolvedValue(view(newest));
  expect(validateMarketView(view(newest), { profile: newest.profile, tagId: newest.tagId, runId: run })).toBeTruthy();
  render(<Wrapper />);
  expect(await screen.findByRole("heading", { name: "합성 스포츠 · 1일 고정 집계" })).toBeVisible();
  expect(marketInsightsApi.view).toHaveBeenCalledExactlyOnceWith({ profile: newest.profile, tagId: 100, runId: run }, expect.any(AbortSignal));
  expect(screen.getByText("1일 평균 합산 CCU")).toBeVisible();
  const link = screen.getByRole("link", { name: "이 고정 집계의 비교 게임과 이전 기간 확인 →" });
  expect(link).toHaveAttribute("href", "/market-insights?profile=recent-1d-v1&tagId=100&runId=" + run);
});

it("keeps real empty catalogs separate from unavailable catalogs and does not request a detail without a ready scope", async () => {
  vi.mocked(serviceApi.games).mockResolvedValue(listing(0));
  vi.mocked(reviewInsightsApi.games).mockResolvedValue({ state: "NOT_CONFIGURED", games: [], genres: [], message: "리뷰 원천 연결 전" });
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "NOT_CONFIGURED", scopes: [], message: "태그 집계 연결 전" });
  render(<Wrapper />);
  expect(await within(screen.getByRole("article", { name: "카탈로그 등록 게임" })).findByText("0개")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "리뷰 분석 게시 게임" })).getByText("미확인")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "태그 집계 게시 범위" })).getByText("미확인")).toBeVisible();
  expect(await screen.findByRole("heading", { name: "표시할 태그 관측 없음" })).toBeVisible();
  expect(marketInsightsApi.view).not.toHaveBeenCalled();
});

it("renders genuine zero CCU as zero while missing metrics remain unavailable", async () => {
  vi.mocked(marketInsightsApi.view).mockResolvedValue({ ...view(scope(), "0"),
    benchmarks: view().benchmarks.slice(0, 1),
    coverage: { targetGames: 1, eligibleGames: 1, excludedGames: 0, expectedSlots: 168, completeSlots: 168, completeSlotCoverage: "1", pairedSlots: 168, pairedSlotCoverage: "1" } });
  render(<Wrapper />);
  expect(await screen.findByText("0명")).toBeVisible();
  expect(screen.queryByText("Steam 전체 평균 CCU")).toBeNull();
});

it("does not replace unavailable metrics with zero and retries only the selected fixed view", async () => {
  const missing = { ...view(), metrics: [{ ...view().metrics[0], state: "UNAVAILABLE" as const, value: null, reason: "SOURCE_UNAVAILABLE" }] };
  vi.mocked(marketInsightsApi.view).mockRejectedValueOnce(new ApiError(503, "SOURCE_UNAVAILABLE")).mockResolvedValue(missing);
  render(<Wrapper />);
  const section = screen.getByRole("region", { name: "가장 최근 기준일의 태그 관측" });
  fireEvent.click(await within(section).findByRole("button", { name: "다시 시도" }));
  expect(await within(section).findByText("미제공")).toBeVisible();
  expect(within(section).queryByText("0명")).toBeNull();
  expect(marketInsightsApi.view).toHaveBeenCalledTimes(2);
  expect(serviceApi.games).toHaveBeenCalledOnce(); expect(marketInsightsApi.scopes).toHaveBeenCalledOnce();
});

it("rejects an invalid catalog count instead of displaying a fabricated total", async () => {
  vi.mocked(serviceApi.games).mockResolvedValue(listing(-1));
  render(<Wrapper />);
  const catalog = screen.getByRole("article", { name: "카탈로그 등록 게임" });
  expect(await within(catalog).findByRole("alert")).toBeVisible();
  expect(within(catalog).queryByText("−1개")).toBeNull();
  expect(within(catalog).queryByText("0개")).toBeNull();
});

it("pins review shortcuts to the selected game, recent period and published snapshot without summing review samples", async () => {
  render(<Wrapper />);
  const link = await screen.findAllByRole("link", { name: "최근 7일 리뷰 분석 →" });
  expect(link[0]).toHaveAttribute("href", `/review-insights?appId=570&days=7&snapshotId=${snapshot}`);
  expect(screen.getByRole("link", { name: "게임 관측 찾아보기 게임별 Steam·YouTube 자료와 관측 기간을 확인합니다." })).toHaveAttribute("href", "/games");
  expect(screen.getAllByRole("link", { name: "리뷰 작성 수·게임 관측 →" })[0]).toHaveAttribute("href", "/games/steam:570?days=7");
  expect(screen.getByText("해당 스냅샷 리뷰 900개 · 실험 모델 분석")).toBeVisible();
  expect(screen.queryByText(/전체 리뷰.*1,600/)).toBeNull();
});

it("retries an individual failed catalog without clearing successfully loaded sections", async () => {
  vi.mocked(serviceApi.games).mockRejectedValueOnce(new ApiError(503, "SOURCE_UNAVAILABLE")).mockResolvedValue(listing());
  render(<Wrapper />);
  const catalog = screen.getByRole("article", { name: "카탈로그 등록 게임" });
  fireEvent.click(await within(catalog).findByRole("button", { name: "다시 시도" }));
  expect(await within(catalog).findByText("458개")).toBeVisible();
  expect(reviewInsightsApi.games).toHaveBeenCalledOnce(); expect(marketInsightsApi.scopes).toHaveBeenCalledOnce();
  expect(serviceApi.games).toHaveBeenCalledTimes(2);
});

it("ignores a late fixed-run response after the session generation changes", async () => {
  const older = deferred<MarketView>();
  vi.mocked(marketInsightsApi.view).mockReturnValueOnce(older.promise).mockResolvedValue(view(scope({ runId: "4" }), "222"));
  const current = render(<Wrapper />);
  await waitFor(() => expect(marketInsightsApi.view).toHaveBeenCalledOnce());
  const firstSignal = vi.mocked(marketInsightsApi.view).mock.calls[0][1]!;
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "AVAILABLE", message: "새 합성 범위", scopes: [scope({ runId: "4" })] });
  current.rerender(<Wrapper generation={2} />);
  expect(firstSignal.aborted).toBe(true);
  expect(await screen.findByText("222명")).toBeVisible();
  await act(async () => { older.resolve(view(scope(), "999")); await older.promise; });
  expect(screen.queryByText("999명")).toBeNull();
  expect(screen.getByRole("link", { name: "이 고정 집계의 비교 게임과 이전 기간 확인 →" })).toHaveAttribute("href", "/market-insights?profile=recent-7d-v1&tagId=701&runId=4");
});
