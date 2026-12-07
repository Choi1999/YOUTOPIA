import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ServiceApp } from "./ServiceApp";
import { reviewInsightsApi } from "./reviewInsightsApi";
import { reviewLexicalApi } from "./reviewLexicalApi";
import { gameNewsApi } from "./gameNewsApi";
import { ApiError, serviceApi, type Detail, type Publications, type RankReport } from "./api";
import { Bars } from "./ChartPages";

const stamp = "2026-11-02T00:00:00Z";
const emptyMetric = { availability: "EMPTY", value: null, observedAt: null };
const detail: Detail = {
  game: {
    gameId: "steam:570", steamAppId: 570, name: "Synthetic Arena",
    developers: { availability: "EMPTY", value: [] },
    releaseAt: { availability: "UNAVAILABLE", value: null },
    steamConnection: "CONNECTED", youtubeConnection: "CONNECTED",
    currentCcu: { availability: "AVAILABLE", value: 0, observedAt: stamp },
    peak24h: emptyMetric, newYoutubeVideos: emptyMetric,
    reviewAvailability: "UNAVAILABLE", freshness: "UNASSESSED",
  },
  asOf: stamp,
  steamPreview: { appId: 570, days: 30, dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] },
  youtubePreviewAvailability: "AVAILABLE",
};
const publications: Publications = {
  appId: 570, days: 30, asOf: stamp, timezone: "Asia/Seoul", dataStatus: "EMPTY",
  coverage: "UNASSESSED", missingPublishedAt: 0, selectedDate: "2026-11-02",
  points: [], videos: { content: [], page: { number: 0, size: 20, totalElements: 0, hasNext: false } },
};
const emptyRank: RankReport = {
  source: "WEEKLY_TOP_SELLERS", category: null, asOf: stamp, freshness: "UNASSESSED",
  calculationVersion: "synthetic-empty-v1",
  charts: { rankOneAtTop: true, weeks: [], lastThreeWeekTrends: [], top20Continuity: [] },
};

beforeEach(() => {
  vi.spyOn(reviewInsightsApi, "games").mockResolvedValue({ state: "NO_DATA", games: [], genres: [], message: "합성 분석 자료 미제공" });
  vi.spyOn(reviewLexicalApi, "view").mockImplementation(async scope => ({
    state: "NO_DATA", appId: scope.appId, days: scope.days, snapshotId: null, contextDigest: null, asOf: null,
    window: null, availableWindow: null, sourceCoverage: "UNAVAILABLE", method: "review-eojeol-incidence-v1",
    stopwordPolicy: "fixed-korean-general-words-v1", modelIndependent: true, totalReviews: 0, currentReviews: 0,
    currentWindowCovered: false, previousWindow: null, previousWindowCovered: false, previousReviews: null,
    comparisonState: "BASELINE_UNAVAILABLE", terms: [], selectedTerm: null, daily: [], limitations: [], message: "합성 어절 원천 미제공",
  }));
  vi.spyOn(gameNewsApi, "view").mockImplementation(async (appId, days) => ({
    state: "NO_SNAPSHOT", appId, gameId: `steam:${appId}`, days, asOf: null, window: null, sourceCoverage: null,
    events: null, method: null, limitations: [], message: "합성 공지 원천 미제공",
  }));
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "request").mockRejectedValue(new ApiError(503, "UNAVAILABLE"));
  vi.spyOn(serviceApi, "me").mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  vi.spyOn(serviceApi, "detail").mockResolvedValue(detail);
  vi.spyOn(serviceApi, "classifications").mockResolvedValue({ state: "EMPTY", options: [], meaning: "" });
  vi.spyOn(serviceApi, "steamTags").mockResolvedValue({ state: "EMPTY", options: [], meaning: "" });
  vi.spyOn(serviceApi, "games").mockResolvedValue({ content: [], page: { number: 0, size: 20, totalElements: 0, totalPages: 0 }, asOf: stamp, dataStatus: "EMPTY", freshness: "UNASSESSED" });
  vi.spyOn(serviceApi, "publications").mockImplementation(async (_game, params) => ({ ...publications, days: Number(params.get("days")) }));
  vi.spyOn(serviceApi, "periods").mockResolvedValue({ content: [], dataStatus: "EMPTY" });
  vi.spyOn(serviceApi, "rankings").mockResolvedValue(emptyRank);
  vi.spyOn(serviceApi, "ccuCharts").mockRejectedValue(new Error("미선택 비교를 요청하면 안 됩니다."));
  vi.spyOn(serviceApi, "composition").mockResolvedValue({ asOf: stamp, dataStatus: "EMPTY", composition: { total: 0, games: 0, nonGames: 0, unknown: 0, gameRatio: null, nonGameRatio: null, unknownRatio: null } });
  vi.spyOn(serviceApi, "video").mockResolvedValue({ from: stamp, to: stamp, mappingBasis: "VIDEO_ID", freshness: "UNASSESSED", comparison: { availability: "UNAVAILABLE", reason: "INSUFFICIENT_OBSERVATIONS", elapsedSeconds: null, cumulativeDifference: null, first: null, last: null }, observations: [] });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllEnvs(); });

it.each([
  ["keywords", "어절 집계 데이터 없음"],
  ["events", "게임 공지 미제공"],
])("shows an explicit empty detail for %s and keeps period/navigation available", async (kind, title) => {
  window.history.replaceState({}, "", `/games/steam:570/${kind}?days=7`);
  render(<ServiceApp />);
  expect(await screen.findByRole("status", { name: title })).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByRole("link", { name: "← 게임 상세" })).toHaveAttribute("href", "/games/steam:570?days=7");
  fireEvent.change(screen.getByLabelText("관측 기간"), { target: { value: "30" } });
  expect(new URLSearchParams(window.location.search).get("days")).toBe("30");
  expect(screen.getByRole("link", { name: "← 게임 상세" })).toHaveAttribute("href", "/games/steam:570?days=30");
  expect(serviceApi.publications).not.toHaveBeenCalled();
});

it("keeps failed analysis context separate from missing analysis data", async () => {
  vi.mocked(serviceApi.detail).mockRejectedValue(new ApiError(503, "DATA_SOURCE_UNAVAILABLE"));
  window.history.replaceState({}, "", "/games/steam:570/keywords");
  render(<ServiceApp />);
  expect(await screen.findByRole("alert")).toHaveTextContent("데이터를 불러오지 못했습니다");
  expect(await screen.findByRole("status", { name: "어절 집계 데이터 없음" })).toBeVisible();
  expect(reviewLexicalApi.view).toHaveBeenCalled();
});

it("disables empty ranking selectors and makes no dependent ranking/CCU request", async () => {
  window.history.replaceState({}, "", "/charts/steam");
  render(<ServiceApp />);
  expect(await screen.findByRole("status", { name: "14 · 활성 Steam 수집 대상 앱 구성 · 데이터 없음" })).toHaveTextContent("0개");
  expect(screen.getByLabelText("관측 원천 / 범주")).toBeDisabled();
  expect(screen.getByLabelText("관측 원천 / 범주")).toHaveTextContent("관측 원천 없음");
  expect(screen.getByLabelText("시작 주차")).toBeDisabled();
  expect(screen.getByLabelText("지역")).toBeEnabled();
  expect(screen.getByRole("status", { name: "CCU 비교 · 데이터 없음" })).toBeVisible();
  expect(serviceApi.rankings).not.toHaveBeenCalled();
  expect(serviceApi.ccuCharts).not.toHaveBeenCalled();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("shows no weekly observations when a valid ranking query returns an empty week list", async () => {
  vi.mocked(serviceApi.periods).mockResolvedValue({ content: [{ source: "WEEKLY_TOP_SELLERS", category: null, start: "2026-10-19T00:00:00Z", end: "2026-10-26T00:00:00Z" }], dataStatus: "AVAILABLE" });
  window.history.replaceState({}, "", "/charts/steam");
  render(<ServiceApp />);
  expect(await screen.findByRole("status", { name: "주간 순위 · 데이터 없음" })).toBeVisible();
  expect(screen.getByLabelText("관측 원천 / 범주")).toBeEnabled();
  expect(screen.getByLabelText("시작 주차")).toBeEnabled();
  expect(serviceApi.rankings).toHaveBeenCalledTimes(1);
});

it("keeps a failed ranking catalog distinguishable from a successful empty catalog", async () => {
  vi.mocked(serviceApi.periods).mockRejectedValue(new ApiError(503, "DATA_SOURCE_UNAVAILABLE"));
  window.history.replaceState({}, "", "/charts/steam");
  render(<ServiceApp />);
  expect(await screen.findByRole("alert")).toHaveTextContent("데이터를 불러오지 못했습니다");
  expect(screen.getByLabelText("관측 원천 / 범주")).toHaveTextContent("관측 원천 확인 실패");
  expect(screen.getByLabelText("시작 주차")).toHaveTextContent("관측 주차 확인 실패");
  expect(serviceApi.rankings).not.toHaveBeenCalled();
});

it("distinguishes an empty bar dataset from a real zero observation", () => {
  const view = render(<Bars title="관측 지표" values={[]} note="선택 범위 7일" />);
  expect(screen.getByRole("status", { name: "관측 지표 · 데이터 없음" })).toHaveTextContent("선택 범위 7일");
  view.rerender(<Bars title="관측 지표" values={[{ label: "실제 관측", value: 0 }]} />);
  expect(screen.queryByRole("status", { name: "관측 지표 · 데이터 없음" })).toBeNull();
  expect(screen.getByRole("img", { name: "관측 지표" })).toBeVisible();
  expect(screen.getAllByText("0").length).toBeGreaterThan(0);
});

it("keeps malformed bar observations separate from a successful empty dataset", () => {
  render(<Bars title="관측 지표" values={[{ label: "손상된 수치", value: Number.NaN }]} />);
  expect(screen.getByText(/관측 상태 미확인/)).toBeVisible();
  expect(screen.queryByRole("status", { name: "관측 지표 · 데이터 없음" })).toBeNull();
  expect(screen.queryByRole("img")).toBeNull();
});

it("keeps publication filters usable while showing an empty page and no empty chart frame", async () => {
  window.history.replaceState({}, "", "/games/steam:570/youtube");
  render(<ServiceApp />);
  expect(await screen.findByRole("status", { name: "게시 영상 · 데이터 없음" })).toHaveTextContent("실제 게시량 0개를 뜻하지 않습니다");
  expect(screen.queryByRole("group", { name: "게시일별 영상 수 차트" })).toBeNull();
  expect(screen.getByText(/일별 관측 데이터 없음/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("게시 영상 기간"), { target: { value: "7" } });
  await waitFor(() => expect(vi.mocked(serviceApi.publications).mock.lastCall?.[1].get("days")).toBe("7"));
  expect(screen.getByRole("link", { name: "← 게임 상세" })).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each([403, 503])("does not disguise a publication HTTP %s error as an empty list", async status => {
  vi.mocked(serviceApi.publications).mockRejectedValue(new ApiError(status, "DATA_SOURCE_UNAVAILABLE"));
  window.history.replaceState({}, "", "/games/steam:570/youtube");
  render(<ServiceApp />);
  expect(await screen.findByRole("alert")).toHaveTextContent("데이터를 불러오지 못했습니다");
  expect(screen.queryByRole("status", { name: "게시 영상 · 데이터 없음" })).toBeNull();
});

it("does not present an incomplete available publication response as empty data", async () => {
  vi.mocked(serviceApi.publications).mockResolvedValue({ ...publications, dataStatus: "AVAILABLE", videos: null });
  window.history.replaceState({}, "", "/games/steam:570/youtube");
  render(<ServiceApp />);
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByRole("status", { name: "게시 영상 · 데이터 없음" })).toBeNull();
});

it("keeps the game list and other filters usable when successful option catalogs are empty", async () => {
  vi.mocked(serviceApi.classifications).mockResolvedValue({ state: "AVAILABLE", options: [], meaning: "" });
  vi.mocked(serviceApi.steamTags).mockResolvedValue({ state: "AVAILABLE", options: [], meaning: "" });
  window.history.replaceState({}, "", "/games");
  render(<ServiceApp />);
  expect(await screen.findByText(/선택 가능한 수집 분류가 없습니다/)).toBeVisible();
  expect(screen.getByText(/선택 가능한 Steam 태그가 없습니다/)).toBeVisible();
  expect(screen.getByLabelText("수집 분류")).toBeDisabled();
  expect(screen.getByLabelText("Steam 태그")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("데이터 판정 기간"), { target: { value: "7" } });
  await waitFor(() => expect(vi.mocked(serviceApi.games).mock.lastCall?.[0].get("days")).toBe("7"));
  expect(screen.queryByRole("alert")).toBeNull();
});

it("does not fetch video statistics before selection and handles an empty observation response", async () => {
  window.history.replaceState({}, "", "/charts/youtube");
  render(<ServiceApp />);
  expect(await screen.findByRole("status", { name: "영상 관측 · 데이터 없음" })).toBeVisible();
  expect(serviceApi.video).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("보조 도구 · 영상별 통계 관측"));
  fireEvent.change(screen.getByLabelText("YouTube 영상 ID"), { target: { value: "abcdefghijk" } });
  fireEvent.click(screen.getByRole("button", { name: "실제 영상 관측 조회" }));
  expect(await screen.findByText(/선택 기간에 저장된 영상 관측이 없습니다/)).toBeVisible();
  expect(serviceApi.video).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("관측 기간")).toBeEnabled();
  expect(screen.queryByRole("alert")).toBeNull();
});
