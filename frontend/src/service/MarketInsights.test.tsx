import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ServiceApp } from "./ServiceApp";
import { ApiError, serviceApi } from "./api";
import { marketInsightsApi, marketNumber, marketRatioPercent, validateMarketAnswer, validateMarketCatalog, validateMarketPrepared, validateMarketView, type MarketAnswer, type MarketContextRequest, type MarketMetric, type MarketPrepared, type MarketRequest, type MarketSelection, type MarketView } from "./marketInsightsApi";

const stamp = "2026-11-30T00:00:00Z", run = "9007199254740993";
const admin = { kind: "ADMIN" as const, id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1", adminGeneration: "2" };
const labels: Record<string, string> = { "ccu.meanTotal": "공통 시점 평균 합산 CCU", "ccu.gameMedian": "같은 게임군 중앙값", "comparison.changeAbsolute": "대응 시점 절대 증감", "comparison.changePercent": "대응 시점 증감률", "concentration.top1Percent": "상위 한 게임 비중" };
function metric(id: string, value: string | null, unit = "명"): MarketMetric { return { id, label: labels[id] ?? id, value, unit, denominator: "168", state: value === null ? "UNAVAILABLE" : "AVAILABLE", reason: value === null ? "INSUFFICIENT_PAIRED_SLOTS" : null }; }
function view(selection: MarketSelection = { profile: "recent-7d-v1", tagId: 100 }): MarketView {
  const benchmarks = [
    { appId: 1, gameName: "합성 작은 게임", alignedSlots: 168, pairedSlots: 168, metrics: [metric("game.mean", "25.125"), metric("game.sharePercent", "25.0936329588", "%"), metric("game.cumulativePercentile", "50", "%"), metric("game.changePercent", "-16.25", "%")] },
    { appId: 2, gameName: "합성 큰 게임", alignedSlots: 168, pairedSlots: 168, metrics: [metric("game.mean", "75"), metric("game.sharePercent", "74.9063670412", "%"), metric("game.cumulativePercentile", "100", "%"), metric("game.changePercent", "-21.052631578947", "%")] },
  ];
  return { state: "READY", profile: selection.profile, tagId: selection.tagId, tagName: selection.tagId === 100 ? "합성 협동 태그" : "합성 생존 태그", runId: selection.runId ?? run, windowDays: 7, slotSeconds: 3600,
    window: { from: "2026-11-23T00:00:00Z", to: stamp, previousFrom: "2026-11-16T00:00:00Z" }, asOf: stamp, membershipCapturedAt: "2026-11-30T00:01:00Z", population: "CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM", calculationVersion: "tag-ccu-exact-slots-v1", minGameCoverage: "0.8", minCompleteSlotCoverage: "0.8",
    coverage: { targetGames: 3, eligibleGames: 2, excludedGames: 1, expectedSlots: 168, completeSlots: 168, completeSlotCoverage: "1", pairedSlots: 168, pairedSlotCoverage: "1" }, comparisonState: "READY",
    metrics: [metric("ccu.meanTotal", "100.125"), metric("ccu.gameMedian", "50.0625"), metric("concentration.top1Percent", "74.9063670412", "%"), metric("comparison.changeAbsolute", "-24.875"), metric("comparison.changePercent", "-19.9", "%")],
    benchmarks, selectedAppId: selection.appId ?? null, selectedGame: benchmarks.find(game => game.appId === selection.appId) ?? null, limitations: ["현재 태그의 관측 포함 게임군입니다."], contextDigest: (selection.appId ? "c" : selection.tagId === 100 ? "a" : "b").repeat(64) };
}
function prepared(input: MarketContextRequest): MarketPrepared {
  const current = view(input);
  return { profile: input.profile, tagId: input.tagId, runId: input.runId, appId: input.appId ?? null, contextDigest: input.contextDigest, answerContextDigest: "d".repeat(64), questionId: input.questionId, questionText: input.text ?? "선택한 태그의 관측 규모와 분포를 설명해 주세요.", answerable: true, reason: "READY", metrics: [...current.metrics, ...(current.selectedGame?.metrics ?? []).map(m => ({ ...m, id: "selected." + m.id, label: "선택 게임 · " + m.label }))], coverage: current.coverage, window: current.window, limitations: current.limitations };
}
function answer(input: MarketRequest, summary = "선택한 게임군의 활동 규모와 편중을 함께 확인합니다."): MarketAnswer {
  const context = prepared(input);
  return { ...context, requestId: input.requestId, replayed: false, basis: "TAG_MARKET_EDA_RUN", summary, observations: [{ text: "같은 시점의 합산 평균과 게임 중앙값을 확인합니다.", metricIds: ["ccu.meanTotal", "ccu.gameMedian"] }], interpretations: [], causeCandidates: [], recommendations: [], limitations: ["관측 범위 밖의 시장으로 일반화하지 않습니다."] };
}
function go(path = "/market-insights?profile=recent-7d-v1&tagId=100") { window.history.replaceState({}, "", path); return render(<ServiceApp />); }
async function prepareSummary() { const button = await screen.findByRole("button", { name: "선택한 태그의 관측 규모와 분포를 설명해 주세요." }); await waitFor(() => expect(button).not.toBeDisabled()); fireEvent.click(button); await screen.findByRole("button", { name: "준비된 통계로 유료 답변 요청" }); }
function openData() { fireEvent.click(screen.getByText("집계 자료 자세히")); }

beforeEach(() => {
  sessionStorage.clear(); vi.stubGlobal("BroadcastChannel", undefined); vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "me").mockResolvedValue(admin);
  vi.spyOn(serviceApi, "chatStatus").mockResolvedValue({ available: false, state: "NOT_CONFIGURED", message: "소개 챗봇 미설정" });
  vi.spyOn(marketInsightsApi, "scopes").mockResolvedValue({ state: "AVAILABLE", scopes: [100, 200].map(tagId => ({ profile: "recent-7d-v1", tagId, tagName: tagId === 100 ? "합성 협동 태그" : "합성 생존 태그", sourceLanguage: "korean", runId: run, windowDays: 7, asOf: stamp, state: "READY" })), message: "게시된 태그 집계" });
  vi.spyOn(marketInsightsApi, "view").mockImplementation(async selection => view(selection));
  vi.spyOn(marketInsightsApi, "status").mockResolvedValue({ available: true, state: "READY", message: "시장 질문 가능", questions: [], accessPolicy: "ADMIN_MARKET_INSIGHTS", maxCustomTextLength: 400 });
  vi.spyOn(marketInsightsApi, "context").mockImplementation(async input => prepared(input));
  vi.spyOn(marketInsightsApi, "answer").mockImplementation(async input => answer(input));
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it("shows persisted signed decimals, scope counts and immutable large run IDs without paid calls", async () => {
  go(); await screen.findByRole("heading", { name: "합성 협동 태그 · 7일 고정 관측" });
  openData();
  expect(within(screen.getByRole("article", { name: "공통 시점 평균 합산 CCU" })).getByText("100.13 명")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "대응 시점 절대 증감" })).getByText("−24.88 명")).toBeVisible();
  expect(screen.getByText("제외 게임")).toBeVisible(); expect(screen.getByText(/수집 충족 조건이며 통계적 신뢰도가 아닙니다/)).toBeVisible();
  expect(screen.getByLabelText("고정 실행 ID")).toHaveValue(run);
  expect(marketInsightsApi.context).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Youtopia 분석 도우미 열기" })).toBeNull();
});
it("describes an archived fixed run as a stored rolling window rather than a live or calendar-week observation", async () => {
  const archivedRun = "8123456789012345";
  vi.mocked(marketInsightsApi.view).mockImplementation(async selection => ({ ...view(selection),
    asOf: "2026-11-16T00:00:00Z", membershipCapturedAt: "2026-11-16T00:01:00Z",
    window: { from: "2026-11-09T00:00:00Z", to: "2026-11-16T00:00:00Z", previousFrom: "2026-11-02T00:00:00Z" } }));
  go("/market-insights?profile=recent-7d-v1&tagId=100&runId=" + archivedRun);
  await screen.findByRole("heading", { name: "합성 협동 태그 · 7일 고정 관측" });
  openData();
  expect(screen.getByLabelText("고정 실행 ID")).toHaveValue(archivedRun);
  expect(vi.mocked(marketInsightsApi.view).mock.calls.at(-1)?.[0]).toMatchObject({ runId: archivedRun });
  expect(screen.getByText(/달력 주간이나 현재 시각 기준의 실시간 값과 구분/)).toBeVisible();
  expect(screen.getByText(/태그 소속 확인 시점에 속한 게임 중/)).toBeVisible();
  expect(screen.getByText(/비교 전용 현재 평균은 위 현재 기간 평균과 다를 수/)).toBeVisible();
  expect(screen.getByText(/여러 주에 걸친 상승·하락 추세를 보여주는 시계열은 아닙니다/)).toBeVisible();
  expect(marketInsightsApi.context).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("lists an expanded tag catalog with per-tag readiness and defaults to available statistics without hiding other states", async () => {
  const scopes = [100, 200, 300, 400, 500, 600].map((tagId, index) => ({ profile: "recent-7d-v1", tagId,
    tagName: "확장 태그 " + tagId, sourceLanguage: "korean", runId: run, windowDays: 7, asOf: stamp,
    state: index === 0 ? "NO_ELIGIBLE_GAMES" : index === 1 ? "INSUFFICIENT_COMPLETE_SLOTS" : "READY" }));
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "AVAILABLE", scopes, message: "동적으로 게시된 태그" });
  go("/market-insights"); await screen.findByRole("heading", { name: "합성 생존 태그 · 7일 고정 관측" });
  const selector = screen.getByLabelText("Steam 태그");
  expect(selector).toHaveValue("300"); expect(within(selector).getAllByRole("option")).toHaveLength(6);
  expect(within(selector).getByRole("option", { name: "확장 태그 100 · 7일 · 관측 포함 게임 없음" })).toBeVisible();
  expect(within(selector).getByRole("option", { name: "확장 태그 200 · 7일 · 공통 관측 부족" })).toBeVisible();
  expect(within(selector).getByRole("option", { name: "확장 태그 600 · 7일 · 분석 가능" })).toBeVisible();
  expect(vi.mocked(marketInsightsApi.view).mock.calls.at(-1)?.[0]).toMatchObject({ tagId: 300, runId: run });
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("preserves an explicitly selected unavailable tag and displays missing metrics instead of replacing the selection", async () => {
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "AVAILABLE", scopes: [100, 200].map(tagId => ({ profile: "recent-7d-v1", tagId,
    tagName: tagId === 100 ? "부족한 태그" : "준비된 태그", sourceLanguage: "korean", runId: run, windowDays: 7, asOf: stamp,
    state: tagId === 100 ? "NO_ELIGIBLE_GAMES" : "READY" })), message: "게시된 두 상태" });
  vi.mocked(marketInsightsApi.view).mockImplementation(async selection => { const current = view(selection); return { ...current,
    state: "NO_ELIGIBLE_GAMES", comparisonState: "NO_ELIGIBLE_GAMES",
    coverage: { ...current.coverage, eligibleGames: 0, excludedGames: 3, completeSlots: 0, completeSlotCoverage: "0", pairedSlots: 0, pairedSlotCoverage: "0" },
    benchmarks: [], selectedAppId: null, selectedGame: null,
    metrics: current.metrics.map(m => ({ ...m, value: null, state: "UNAVAILABLE", reason: "NO_ELIGIBLE_GAMES" })) }; });
  go(); await screen.findByText(/관측 충족 조건을 만족한 게임이 없습니다/);
  openData();
  expect(screen.getByLabelText("Steam 태그")).toHaveValue("100");
  expect(within(screen.getByRole("article", { name: "공통 시점 평균 합산 CCU" })).getByText("미제공")).toBeVisible();
  expect(vi.mocked(marketInsightsApi.view).mock.calls.at(-1)?.[0]).toMatchObject({ tagId: 100, runId: run });
  expect(screen.getByRole("heading", { name: "질문 근거 데이터 없음" })).toBeVisible();
  expect(screen.getByLabelText("선택한 태그 통계에 질문하기")).toBeDisabled();
  const question = screen.getByRole("button", { name: "선택한 태그의 관측 규모와 분포를 설명해 주세요." });
  expect(question).toBeDisabled(); fireEvent.click(question);
  expect(marketInsightsApi.status).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "호출 상태 다시 확인" })).toBeNull();
  expect(marketInsightsApi.context).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("requires a separate explicit paid click after free preparation, without any review quotes", async () => {
  go(); await prepareSummary(); expect(marketInsightsApi.context).toHaveBeenCalledTimes(1); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
  expect(screen.getByText(/유료 답변은 아직 요청하지 않았습니다/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }));
  expect(await screen.findByText("선택한 게임군의 활동 규모와 편중을 함께 확인합니다.")).toBeVisible();
  expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1);
  expect(vi.mocked(marketInsightsApi.answer).mock.calls[0][0]).toMatchObject({ runId: run, tagId: 100, profile: "recent-7d-v1", contextDigest: "a".repeat(64), questionId: "SUMMARY" });
  expect(screen.queryByText(/유료 답변은 아직 요청하지 않았습니다/)).toBeNull();
});
it("announces an actual completed answer before its statistics and focuses it only once", async () => {
  let finish!: (result: MarketAnswer) => void;
  let original!: MarketRequest;
  vi.mocked(marketInsightsApi.answer).mockImplementation(input => {
    original = input;
    return new Promise(resolve => { finish = resolve; });
  });
  const descriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
  try {
    go();
    await prepareSummary();
    expect(screen.queryByText(/답변 생성 완료/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }));
    expect(await screen.findByText("확인한 통계로 답변을 기다리고 있습니다.")).toBeVisible();
    expect(screen.queryByRole("article", { name: "선택한 자료에 대한 답변" })).toBeNull();
    await act(async () => finish(answer(original)));
    const card = await screen.findByRole("article", { name: "선택한 자료에 대한 답변" });
    const sources = screen.getByRole("region", { name: "질문에 준비된 통계" });
    expect(within(card).getByRole("status")).toHaveTextContent("답변 생성 완료");
    expect(within(card).getByText("합성 협동 태그 · 이번 포함 게임군 전체 · 7일 고정 관측")).toBeVisible();
    expect(card.compareDocumentPosition(sources) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card).toHaveFocus();
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(scroll.mock.contexts[0]).toBe(card);
    const citation = within(card).getByRole("link", { name: "공통 시점 평균 합산 CCU: 100.13 명" });
    fireEvent.click(citation);
    const target = document.getElementById(citation.getAttribute("href")!.slice(1))!;
    expect(target).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "호출 상태 다시 확인" }));
    await waitFor(() => expect(marketInsightsApi.status).toHaveBeenCalledTimes(2));
    expect(target).toHaveFocus();
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1);
  } finally {
    if (descriptor) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", descriptor);
    else delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  }
});
it("keeps unique answer limitations in a closed disclosure without hiding the answer", async () => {
  vi.mocked(marketInsightsApi.answer).mockImplementation(async input => ({ ...answer(input), limitations: ["합성 답변의 제한 조건입니다.", "합성 답변의 제한 조건입니다."] }));
  go();
  await prepareSummary();
  fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }));
  const card = await screen.findByRole("article", { name: "선택한 자료에 대한 답변" });
  const disclosure = within(card).getByText("답변의 한계와 해석 기준").closest("details")!;
  expect(disclosure.open).toBe(false);
  expect(within(card).getAllByText("합성 답변의 제한 조건입니다.")).toHaveLength(1);
  expect(within(card).getByText("합성 답변의 제한 조건입니다.")).not.toBeVisible();
  expect(within(card).getByText("선택한 게임군의 활동 규모와 편중을 함께 확인합니다.")).toBeVisible();
  fireEvent.click(within(disclosure).getByText("답변의 한계와 해석 기준"));
  expect(within(card).getByText("합성 답변의 제한 조건입니다.")).toBeVisible();
  expect(screen.getByText(/전체 통계와 정밀값 보기/).closest("details")!.open).toBe(false);
  expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1);
});
it("opens the exact prepared statistic from an answer citation and retains its fixed scope", async () => {
  go();
  await prepareSummary();
  fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }));
  const citation = await screen.findByRole("link", { name: "공통 시점 평균 합산 CCU: 100.13 명" });
  const target = document.getElementById(citation.getAttribute("href")!.slice(1))!;
  const disclosure = target.closest("details")!;
  const outer = disclosure.parentElement!.closest("details")!;
  expect(disclosure.open).toBe(false);
  expect(outer.open).toBe(false);
  fireEvent.click(citation);
  expect(disclosure.open).toBe(true);
  expect(outer.open).toBe(true);
  expect(target).toHaveFocus();
  expect(within(target).getByText("100.125 명")).toBeVisible();
  expect(citation.getAttribute("href")).toContain("d".repeat(64));
  expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1);
});
it("removes the previous change summary immediately while another tag's statistics are pending", async () => {
  go();
  await screen.findByRole("heading", { name: "이번 관측에서 확인할 변화" });
  let resolve!: (next: MarketView) => void;
  vi.mocked(marketInsightsApi.view).mockImplementation(selection => new Promise(next => {
    resolve = () => next(view(selection));
  }));
  fireEvent.change(screen.getByLabelText("Steam 태그"), { target: { value: "200" } });
  expect(screen.queryByRole("heading", { name: "이번 관측에서 확인할 변화" })).toBeNull();
  await waitFor(() => expect(vi.mocked(marketInsightsApi.view).mock.calls.at(-1)?.[0].tagId).toBe(200));
  await act(async () => resolve(view({ profile: "recent-7d-v1", tagId: 200 })));
  expect(await screen.findByRole("heading", { name: "이번 관측에서 확인할 변화" })).toBeVisible();
  expect(screen.getByRole("heading", { name: "합성 생존 태그 · 7일 고정 관측" })).toBeVisible();
});
it.each(["game", "period"])("removes the old change summary immediately on a %s selection", async selection => {
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "AVAILABLE", scopes: ["recent-7d-v1", "recent-3d-v1"].map(profile => ({ profile, tagId: 100, tagName: "합성 협동 태그", sourceLanguage: "korean", runId: run, windowDays: profile === "recent-7d-v1" ? 7 : 3, asOf: stamp, state: "READY" })), message: "합성 기간별 집계" });
  go();
  await screen.findByRole("heading", { name: "이번 관측에서 확인할 변화" });
  vi.mocked(marketInsightsApi.view).mockImplementation(() => new Promise(() => {}));
  fireEvent.change(screen.getByLabelText(selection === "game" ? "비교 게임" : "집계 조건"), { target: { value: selection === "game" ? "1" : "recent-3d-v1" } });
  expect(screen.queryByRole("heading", { name: "이번 관측에서 확인할 변화" })).toBeNull();
  await waitFor(() => expect(vi.mocked(marketInsightsApi.view).mock.calls.at(-1)?.[0]).toMatchObject(selection === "game" ? { appId: 1 } : { profile: "recent-3d-v1" }));
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("keeps the selected game's exact metrics and fixed scope through free preparation and the explicit paid request", async () => {
  vi.mocked(marketInsightsApi.answer).mockImplementation(async input => ({ ...answer(input),
    observations: [{ text: "선택한 작은 게임의 같은 시점 평균을 확인합니다.", metricIds: ["selected.game.mean"] }] }));
  go("/market-insights?profile=recent-7d-v1&tagId=100&runId=" + run + "&appId=1");
  await prepareSummary();
  const preparedRegion = screen.getByRole("region", { name: "질문에 준비된 통계" });
  expect(within(preparedRegion).getByRole("article", { name: "선택 게임 · game.mean" })).toHaveTextContent("25.13 명");
  expect(vi.mocked(marketInsightsApi.context).mock.calls[0][0]).toMatchObject({ profile: "recent-7d-v1", tagId: 100, runId: run, appId: 1, contextDigest: "c".repeat(64) });
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }));
  await screen.findByText("선택 게임 · game.mean: 25.13 명");
  expect(within(screen.getByRole("article", { name: "선택한 자료에 대한 답변" })).getByText("합성 협동 태그 · 합성 작은 게임 · 7일 고정 관측")).toBeVisible();
  const [request, source] = vi.mocked(marketInsightsApi.answer).mock.calls[0];
  expect(request).toMatchObject({ profile: "recent-7d-v1", tagId: 100, runId: run, appId: 1, contextDigest: "c".repeat(64), answerContextDigest: source.answerContextDigest });
  expect(source.metrics.find(m => m.id === "selected.game.mean")).toMatchObject({ value: "25.125", state: "AVAILABLE" });
  expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1);
});
it("allows free context without provider availability and never answers when status merely becomes ready", async () => {
  vi.mocked(marketInsightsApi.status).mockResolvedValue({ available: false, state: "NOT_CONFIGURED", message: "시장 제공자 미설정", questions: [], accessPolicy: "ADMIN_MARKET_INSIGHTS", maxCustomTextLength: 400 });
  go(); await prepareSummary(); const paid = screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }); expect(paid).toBeDisabled();
  vi.mocked(marketInsightsApi.status).mockResolvedValue({ available: true, state: "READY", message: "시장 제공자 준비됨", questions: [], accessPolicy: "ADMIN_MARKET_INSIGHTS", maxCustomTextLength: 400 });
  fireEvent.click(screen.getByRole("button", { name: "호출 상태 다시 확인" })); await screen.findByText("시장 제공자 준비됨"); expect(paid).not.toBeDisabled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("prioritizes four selected-game metrics and keeps all exact values behind a closed disclosure before a paid click", async () => {
  go("/market-insights?profile=recent-7d-v1&tagId=100&runId=" + run + "&appId=1");
  const question = await screen.findByRole("button", { name: "선택한 게임의 비교 게임군 내 위치를 설명해 주세요." });
  await waitFor(() => expect(question).not.toBeDisabled());
  fireEvent.click(question);
  const paid = await screen.findByRole("button", { name: "준비된 통계로 유료 답변 요청" });
  const region = screen.getByRole("region", { name: "질문에 준비된 통계" });
  const questionDetails = within(region).getByText("질문에 사용한 통계 자세히").closest("details")!;
  expect(questionDetails.open).toBe(false);
  fireEvent.click(within(questionDetails).getByText("질문에 사용한 통계 자세히"));
  const cards = within(region).getAllByRole("article");
  expect(cards).toHaveLength(4);
  expect(cards.map(card => card.getAttribute("aria-label"))).toEqual([
    "선택 게임 · game.mean", "선택 게임 · game.cumulativePercentile", "선택 게임 · game.sharePercent", "선택 게임 · game.changePercent",
  ]);
  expect(cards[0]).toHaveTextContent("25.13 명");
  expect(cards[2]).toHaveTextContent("25.09%");
  expect(cards[3]).toHaveTextContent("−16.25%");
  const disclosure = within(region).getByText(/전체 통계와 정밀값 보기/).closest("details")!;
  expect(disclosure.open).toBe(false);
  expect(paid.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
  fireEvent.click(within(disclosure).getByText(/전체 통계와 정밀값 보기/));
  expect(within(disclosure).getByText("25.125 명")).toBeVisible();
  expect(within(disclosure).getByText("25.0936329588%")).toBeVisible();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("rounds large decimal strings without losing integer digits and keeps tiny nonzero values distinct from real zero and missing data", async () => {
  vi.mocked(marketInsightsApi.view).mockImplementation(async selection => {
    const current = view(selection);
    const values = ["900719925474099312345678.995", "0.000", null, "-0.000000000000000123", "0.000001"];
    return { ...current, metrics: current.metrics.map((item, index) => metric(item.id, values[index], item.unit)) };
  });
  go();
  await screen.findByRole("heading", { name: "합성 협동 태그 · 7일 고정 관측" });
  openData();
  expect(within(screen.getByRole("article", { name: "공통 시점 평균 합산 CCU" })).getByText("900,719,925,474,099,312,345,679 명")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "같은 게임군 중앙값" })).getByText("0 명")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "상위 한 게임 비중" })).getByText("미제공")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "대응 시점 절대 증감" })).getByText("−(0.01 명 미만)")).toBeVisible();
  expect(within(screen.getByRole("article", { name: "대응 시점 증감률" })).getByText("0.01% 미만")).toBeVisible();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("discloses each interpretation limit once without repeating the page's common limits in the prepared context", async () => {
  const extra = "이 질문은 대응 시점의 관측만 설명합니다.";
  vi.mocked(marketInsightsApi.context).mockImplementation(async input => {
    const current = prepared(input);
    return { ...current, limitations: [...current.limitations, ...current.limitations, extra, extra] };
  });
  go();
  await prepareSummary();
  expect(screen.getAllByText("현재 태그의 관측 포함 게임군입니다.")).toHaveLength(1);
  expect(screen.getAllByText(extra)).toHaveLength(1);
  expect(screen.getByText(extra)).not.toBeVisible();
  fireEvent.click(screen.getByText("질문에 사용한 통계 자세히"));
  fireEvent.click(screen.getByText("이 질문의 추가 해석 기준"));
  expect(screen.getByText(extra)).toBeVisible();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("withholds a paid response when the requested comparison has no usable statistics", async () => {
  vi.mocked(marketInsightsApi.context).mockImplementation(async input => ({ ...prepared(input), answerable: false, reason: "COMPARISON_UNAVAILABLE" }));
  go(); const button = await screen.findByRole("button", { name: "같은 게임군과 대응 관측 시점의 이전 기간 비교를 설명해 주세요." }); await waitFor(() => expect(button).not.toBeDisabled()); fireEvent.click(button);
  await screen.findByText(/이전 기간 비교가 준비되지 않아/); expect(screen.queryByRole("button", { name: "준비된 통계로 유료 답변 요청" })).toBeNull(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("aborts pending preparation on a tag change and discards the late old context", async () => {
  let resolve!: (v: MarketPrepared) => void, original!: MarketContextRequest;
  vi.mocked(marketInsightsApi.context).mockImplementation(input => { original = input; return new Promise(r => { resolve = r; }); });
  go(); const button = await screen.findByRole("button", { name: "선택한 태그의 관측 규모와 분포를 설명해 주세요." }); await waitFor(() => expect(button).not.toBeDisabled()); fireEvent.click(button);
  await waitFor(() => expect(marketInsightsApi.context).toHaveBeenCalledTimes(1)); const signal = vi.mocked(marketInsightsApi.context).mock.calls[0][3]!;
  fireEvent.change(screen.getByLabelText("Steam 태그"), { target: { value: "200" } }); await screen.findByRole("heading", { name: "합성 생존 태그 · 7일 고정 관측" });
  expect(signal.aborted).toBe(true); await act(async () => resolve(prepared(original)));
  expect(screen.queryByRole("button", { name: "준비된 통계로 유료 답변 요청" })).toBeNull(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("discards a late paid answer when the comparison game changes", async () => {
  let resolve!: (v: MarketAnswer) => void, original!: MarketRequest;
  vi.mocked(marketInsightsApi.answer).mockImplementation(input => { original = input; return new Promise(r => { resolve = r; }); });
  go(); await prepareSummary(); fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" })); await waitFor(() => expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1));
  const signal = vi.mocked(marketInsightsApi.answer).mock.calls[0][3]!;
  fireEvent.change(screen.getByLabelText("비교 게임"), { target: { value: "1" } }); await screen.findByRole("heading", { name: "합성 작은 게임 · 선택 게임 통계" });
  expect(signal.aborted).toBe(true); await act(async () => resolve(answer(original, "표시하면 안 되는 오래된 답변")));
  expect(screen.queryByText("표시하면 안 되는 오래된 답변")).toBeNull(); expect(window.location.search).toContain("runId=" + run);
});
it("clears prepared context when question text or the administrator identity changes", async () => {
  go(); await prepareSummary(); fireEvent.change(screen.getByLabelText("선택한 태그 통계에 질문하기"), { target: { value: "현재 분포에서 어떤 점을 확인할까" } });
  expect(screen.queryByRole("button", { name: "준비된 통계로 유료 답변 요청" })).toBeNull();
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED")); act(() => window.dispatchEvent(new Event("youtopia-session-changed")));
  await screen.findByText(/질문은 관리자 시연 계정/); expect(screen.getByRole("button", { name: "질문 자료 무료 준비" })).toBeDisabled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("keeps a failed paid request explicit and reuses the original UUID only on manual reconciliation", async () => {
  vi.mocked(marketInsightsApi.answer).mockRejectedValue(new ApiError(0, "REQUEST_TIMEOUT"));
  go(); await prepareSummary(); fireEvent.click(screen.getByRole("button", { name: "준비된 통계로 유료 답변 요청" }));
  await screen.findByText(/자동 재전송하지 않습니다/); const first = vi.mocked(marketInsightsApi.answer).mock.calls[0][0];
  expect(marketInsightsApi.answer).toHaveBeenCalledTimes(1); fireEvent.click(screen.getByRole("button", { name: "동일 요청으로 다시 확인" }));
  await waitFor(() => expect(marketInsightsApi.answer).toHaveBeenCalledTimes(2)); expect(vi.mocked(marketInsightsApi.answer).mock.calls[1][0]).toEqual(first);
});
it("shows no source data as unavailable rather than zero and makes no answer request", async () => {
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "NOT_CONFIGURED", scopes: [], message: "분석 스키마 미연결" });
  go("/market-insights?profile=recent-7d-v1&tagId=100&runId=" + run); await screen.findByRole("heading", { name: "태그 시장 분석이 아직 연결되지 않았습니다." });
  expect(screen.getByText(/태그 집계 데이터 없음/)).toBeVisible();
  expect(screen.getByLabelText("집계 조건")).toHaveValue("recent-7d-v1"); expect(screen.getByLabelText("집계 조건")).toBeDisabled();
  expect(screen.getByLabelText("Steam 태그")).toHaveValue("100"); expect(screen.getByLabelText("Steam 태그")).toBeDisabled();
  expect(screen.getByLabelText("고정 실행 ID")).toHaveValue(run); expect(screen.getByRole("button", { name: "이 실행 조회" })).toBeDisabled();
  expect(screen.queryByText("관측 데이터를 불러오고 있습니다.")).toBeNull();
  expect(marketInsightsApi.view).not.toHaveBeenCalled(); expect(marketInsightsApi.status).not.toHaveBeenCalled(); expect(marketInsightsApi.context).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("does not fetch stale detail URLs while an empty catalog is loading or after it resolves", async () => {
  let finish!: (value: Awaited<ReturnType<typeof marketInsightsApi.scopes>>) => void;
  vi.mocked(marketInsightsApi.scopes).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  go("/market-insights?profile=recent-7d-v1&tagId=200");
  expect(await screen.findByText("관측 데이터를 불러오고 있습니다.")).toBeVisible(); expect(marketInsightsApi.view).not.toHaveBeenCalled();
  await act(async () => finish({ state: "EMPTY", scopes: [], message: "게시된 태그 집계가 없습니다." }));
  expect(await screen.findByRole("heading", { name: "게시된 태그 집계가 없습니다." })).toBeVisible();
  expect(screen.queryByText("관측 데이터를 불러오고 있습니다.")).toBeNull(); expect(screen.getByLabelText("Steam 태그")).toHaveValue("200");
  expect(marketInsightsApi.view).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("does not disguise a catalog permission failure as an empty or zero result", async () => {
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "PERMISSION_UNCONFIRMED", scopes: [], message: "집계 조회 권한 미확인" });
  go(); await screen.findByRole("heading", { name: "태그 집계 조회 권한을 확인할 수 없습니다." });
  expect(screen.getByRole("alert")).toHaveTextContent("집계 조회 권한 미확인");
  expect(screen.queryByText(/태그 집계 데이터 없음/)).toBeNull(); expect(marketInsightsApi.view).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("shows an uninstalled aggregate view as an unconnected data source without requesting details", async () => {
  vi.mocked(marketInsightsApi.scopes).mockResolvedValue({ state: "PENDING_CONTRACT", scopes: [], message: "집계 뷰 연결 준비 중" });
  go(); await screen.findByRole("heading", { name: "태그 집계 조회가 준비되지 않았습니다." });
  expect(screen.getByText(/태그 집계 데이터 없음/)).toBeVisible(); expect(screen.queryByRole("alert")).toBeNull();
  expect(marketInsightsApi.view).not.toHaveBeenCalled(); expect(marketInsightsApi.context).not.toHaveBeenCalled(); expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("keeps measured zero CCU available for free question preparation", async () => {
  vi.mocked(marketInsightsApi.view).mockImplementation(async selection => { const current = view(selection); return { ...current, metrics: current.metrics.map(m => m.id === "ccu.meanTotal" ? { ...m, value: "0" } : m) }; });
  go(); const button = await screen.findByRole("button", { name: "선택한 태그의 관측 규모와 분포를 설명해 주세요." });
  await waitFor(() => expect(button).not.toBeDisabled());
  openData();
  expect(within(screen.getByRole("article", { name: "공통 시점 평균 합산 CCU" })).getByText("0 명")).toBeVisible();
  expect(screen.queryByRole("heading", { name: "질문 근거 데이터 없음" })).toBeNull();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("keeps the insight workspace and exact scope visible while detailed statistics stay closed", async () => {
  go();
  const workspace = await screen.findByRole("region", { name: "시장 인사이트" });
  expect(within(workspace).getByRole("heading", { name: "이번 관측에서 확인할 변화" })).toBeVisible();
  expect(within(workspace).getByRole("heading", { name: "태그 시장 인사이트 도우미" })).toBeVisible();
  expect(within(workspace).getByText(/대상 3개 중 관측 조건을 충족한 2개 게임/)).toBeVisible();
  expect(within(workspace).getByText(/제외된 1개 게임의 규모와 변화/)).toBeVisible();
  expect(within(workspace).getByText(/2026\. 11\. 23\..*2026\. 11\. 30\./)).toBeVisible();
  expect(screen.getByText("집계 자료 자세히").closest("details")!.open).toBe(false);
  expect(screen.getByText("고정 실행 선택").closest("details")!.open).toBe(false);
  expect(within(screen.getByRole("article", { name: "공통 시점 평균 합산 CCU" })).getByText("100.13 명")).not.toBeVisible();
  expect(marketInsightsApi.context).not.toHaveBeenCalled();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("names the actual chat target and returns to the existing game selector without creating another selection", async () => {
  go();
  const initial = await screen.findByRole("region", { name: "현재 질문 대상" });
  expect(initial).toHaveTextContent("합성 협동 태그 · 이번 포함 게임군 전체 · 7일 고정 관측");
  fireEvent.change(screen.getByLabelText("비교 게임"), { target: { value: "1" } });
  await waitFor(() => expect(screen.getByRole("region", { name: "현재 질문 대상" })).toHaveTextContent("합성 협동 태그 · 합성 작은 게임 · 7일 고정 관측"));
  expect(screen.getAllByRole("combobox", { name: "비교 게임" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("link", { name: "질문 대상 바꾸기" }));
  expect(screen.getByLabelText("비교 게임")).toHaveFocus();
  expect(screen.getByLabelText("비교 게임")).toHaveValue("1");
  expect(marketInsightsApi.context).not.toHaveBeenCalled();
  expect(marketInsightsApi.answer).not.toHaveBeenCalled();
});
it("opens the collapsed data when a visible change-summary link points to its statistics", async () => {
  go();
  await screen.findByRole("region", { name: "시장 인사이트" });
  const raw = screen.getByText("집계 자료 자세히").closest("details")!;
  expect(raw.open).toBe(false);
  fireEvent.click(screen.getByRole("link", { name: "기간 비교 통계 확인" }));
  expect(raw.open).toBe(true);
  expect(document.getElementById("market-comparison")).toHaveFocus();
  expect(screen.getByText(/비교 전용 현재 평균은 위 현재 기간 평균과 다를 수/)).toBeVisible();
});
it("preserves decimal text and distinguishes negative values, exact zero, and missing data", () => {
  expect(marketNumber("900719925474099312345678.125000")).toBe("900,719,925,474,099,312,345,678.125");
  expect(marketNumber("-0.000000000000000123")).toBe("−0.000000000000000123"); expect(marketNumber("0.000")).toBe("0"); expect(marketNumber(null)).toBe("미제공");
  expect(marketRatioPercent("0.97619047619047619048")).toBe("97.619047619047619048%");
});
it("rejects altered coverage, wrong run and selected-game mixing while retaining nullable real metrics", () => {
  const selection = { profile: "recent-7d-v1", tagId: 100, runId: run }, current = view(selection);
  expect(validateMarketView(current, selection)).toBe(current);
  expect(() => validateMarketView({ ...current, runId: "9007199254740992" }, selection)).toThrow(ApiError);
  expect(() => validateMarketView({ ...current, coverage: { ...current.coverage, excludedGames: 0 } }, selection)).toThrow(ApiError);
  expect(() => validateMarketView({ ...current, metrics: [metric("ccu.meanTotal", "NaN")] }, selection)).toThrow(ApiError);
  const missing = { ...current, metrics: [metric("ccu.meanTotal", "0"), metric("comparison.changePercent", null, "%")] }; expect(validateMarketView(missing, selection)).toBe(missing);
  const wrongSelected = { ...current, selectedAppId: 1, selectedGame: { ...current.benchmarks[1], appId: 1 } }; expect(() => validateMarketView(wrongSelected, { ...selection, appId: 1 })).toThrow(ApiError);
});
it("rejects replaced prepared numbers, invented citations and answer-context replacements", () => {
  const current = view(), input: MarketContextRequest = { profile: current.profile, tagId: current.tagId, runId: run, contextDigest: current.contextDigest, questionId: "SUMMARY" }, context = prepared(input), request = { ...input, requestId: "11111111-1111-4111-8111-111111111111", answerContextDigest: context.answerContextDigest };
  expect(validateMarketPrepared(context, input, current)).toBe(context); expect(validateMarketAnswer(answer(request), request, context).basis).toBe("TAG_MARKET_EDA_RUN");
  expect(() => validateMarketPrepared({ ...context, metrics: [{ ...context.metrics[0], value: "999" }, ...context.metrics.slice(1)] }, input, current)).toThrow(ApiError);
  expect(() => validateMarketAnswer({ ...answer(request), observations: [{ text: "잘못된 근거", metricIds: ["invented"] }] }, request, context)).toThrow(ApiError);
  expect(() => validateMarketAnswer({ ...answer(request), answerContextDigest: "e".repeat(64) }, request, context)).toThrow(ApiError);
});
it("keeps catalog labels scoped to a unique profile/tag and rejects silent catalog truncation states", () => {
  const scope = { profile: "recent-7d-v1", tagId: 100, tagName: "합성", sourceLanguage: "korean", runId: run, windowDays: 7, asOf: stamp, state: "READY" };
  expect(() => validateMarketCatalog({ state: "AVAILABLE", message: "", scopes: [scope, scope] })).toThrow(ApiError);
  expect(() => validateMarketCatalog({ state: "EMPTY", message: "", scopes: [scope] })).toThrow(ApiError);
});
