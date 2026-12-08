import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ReviewChangeSummary } from "./ReviewChangeSummary";
import { ServiceApp } from "./ServiceApp";
import { serviceApi } from "./api";
import {
  reviewInsightsApi,
  type InsightContextRequest,
  type InsightPrepared,
  type InsightRecentActivity,
  type InsightReviewPeriodActivity,
  type ReviewInsightView,
} from "./reviewInsightsApi";

const day = 86400000;
const cutoff = Date.parse("2026-11-30T15:00:00Z");
const iso = (value: number) => new Date(value).toISOString();
const snapshot = "12345678-1234-4234-8234-123456789abc";
const quote = "합성 테스트 리뷰입니다.";
const excerpt = {
  id: "E/1", reviewId: "synthetic-review", quote, start: 0, end: Array.from(quote).length,
  textSha256: "c".repeat(64), createdAt: iso(cutoff - day), labels: [],
  sourceUrl: "https://steamcommunity.com/recommended/570/",
};

function period(days: 7 | 30, current = 8, previous = 4): InsightReviewPeriodActivity {
  return {
    days,
    currentWindow: { from: iso(cutoff - days * day), to: iso(cutoff) },
    previousWindow: { from: iso(cutoff - 2 * days * day), to: iso(cutoff - days * day) },
    currentCount: current, previousCount: previous, currentWindowCovered: true, previousWindowCovered: true,
    comparisonState: previous === 0 ? "ZERO_BASELINE" : "READY",
    changeCount: current - previous, changePercent: previous === 0 ? null : (current - previous) * 100 / previous,
  };
}

function view(week = period(7), month = period(30, 20, 30)): ReviewInsightView {
  const current = month.currentCount!;
  const daily = Array.from({ length: 30 }, (_, index) => ({
    date: iso(cutoff - (30 - index) * day + 9 * 3600000).slice(0, 10),
    window: { from: iso(cutoff - (30 - index) * day), to: iso(cutoff - (29 - index) * day) },
    count: index === 0 ? current - week.currentCount! : index === 29 ? week.currentCount! : 0,
    completeDay: true,
  }));
  return {
    state: current === 0 ? "NO_DATA" : "READY", appId: 570, gameName: "Synthetic Arena", days: 30,
    snapshotId: snapshot, contextDigest: "a".repeat(64), asOf: iso(cutoff + day),
    window: { from: iso(cutoff - 30 * day), to: iso(cutoff) }, genres: [], language: "korean",
    qualityStatus: "EXPERIMENTAL", modelVersion: "synthetic-model", taxonomyVersion: "v0.6",
    counts: { collected: current, analyzed: current, labeled: 0, noAspectPredicted: current, failed: 0, abstained: 0 },
    aspects: [], metrics: [], evidence: [excerpt], limitations: [], message: "합성 자료",
    recentActivity: {
      state: "COMPLETE_FOR_QUERY", timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul", asOf: iso(cutoff),
      availableWindow: { from: iso(cutoff - 60 * day), to: iso(cutoff) }, periods: [week, month], daily, limitations: [],
    },
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("review change summaries", () => {
  it("shows absolute counts and opposing window directions without declaring a sustained trend", () => {
    render(<ReviewChangeSummary view={view()} />);
    const week = screen.getByLabelText("7일 변화 요약");
    const month = screen.getByLabelText("30일 변화 요약");
    expect(within(week).getByText("8건")).toBeVisible();
    expect(within(week).getByText("직전 7일 4건보다 4건 늘었습니다.")).toBeVisible();
    expect(within(month).getByText("직전 30일 30건보다 10건 줄었습니다.")).toBeVisible();
    expect(screen.getByText(/최근 7일과 30일의 증감 방향이 다릅니다/)).toHaveTextContent("지속적인 증가나 감소로 단정하지 말고 일별 분포를 확인하세요.");
    expect(screen.getByText(/작성량만으로 변화의 원인이나 긍정·부정을 판단하지 않습니다/)).toBeVisible();
  });

  it("does not turn matching aggregate changes into a day-by-day increase claim", () => {
    render(<ReviewChangeSummary view={view(period(7, 8, 4), period(30, 20, 10))} />);
    expect(screen.queryByText(/증감 방향이 다릅니다/)).toBeNull();
    expect(screen.queryByText(/지속적인 증가/)).toBeNull();
    expect(screen.getByText(/일별 분포에서 특정 날짜에 작성이 몰렸는지/)).toBeVisible();
  });

  it("never interprets counts or stale comparison fields in a partial source as confirmed growth", () => {
    const current = view();
    current.recentActivity!.state = "PARTIAL";
    render(<ReviewChangeSummary view={current} />);
    expect(screen.getAllByText("부분 수집 자료라 직전 기간 대비 증가·감소를 요약하지 않습니다.")).toHaveLength(2);
    expect(screen.queryByText(/건 늘었습니다|건 줄었습니다/)).toBeNull();
    expect(screen.queryByText(/^직전 기간 대비 [+-]?[0-9]/)).toBeNull();
    expect(screen.queryByText(/증감 방향이 다릅니다/)).toBeNull();
  });

  it("distinguishes an incomplete current window from an unavailable previous window", () => {
    const week = { ...period(7, 0, 0), previousCount: null, previousWindowCovered: false, comparisonState: "PREVIOUS_WINDOW_UNAVAILABLE" as const, changeCount: null, changePercent: null };
    const month = { ...period(30, 0, 0), previousCount: null, currentWindowCovered: false, previousWindowCovered: false, comparisonState: "CURRENT_WINDOW_PARTIAL" as const, changeCount: null, changePercent: null };
    render(<ReviewChangeSummary view={view(week, month)} />);
    expect(within(screen.getByLabelText("7일 변화 요약")).getByText("직전 7일의 수집 범위가 확인되지 않아 증감은 미제공입니다.")).toBeVisible();
    expect(within(screen.getByLabelText("30일 변화 요약")).getByText("최근 30일 전체를 덮는 자료가 없어 직전 기간과 비교하지 않습니다.")).toBeVisible();
    expect(screen.getAllByText("이 게임·언어·작성 기간의 조회 조건에서 확인된 0건입니다.")).toHaveLength(1);
    expect(within(screen.getByLabelText("30일 변화 요약")).getByText("일부 수집 범위에서 확보한 작성량")).toBeVisible();
  });

  it.each([undefined, null, { state: "UNAVAILABLE", timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul", asOf: null, availableWindow: null, periods: [], daily: [], limitations: [] } as InsightRecentActivity])(
    "shows an absent or unsupported contract without fabricating zero counts",
    recentActivity => {
      render(<ReviewChangeSummary view={{ ...view(), recentActivity }} />);
      expect(screen.getByText(/작성일 기준 자료가 없어 최근 7일·30일의 변화를 요약할 수 없습니다/)).toBeVisible();
      expect(screen.queryByLabelText("7일 변화 요약")).toBeNull();
      expect(screen.queryByLabelText("30일 변화 요약")).toBeNull();
    },
  );

  it("keeps a zero baseline count while withholding its percentage", () => {
    render(<ReviewChangeSummary view={view(period(7, 5, 0), period(30, 5, 5))} />);
    const week = screen.getByLabelText("7일 변화 요약");
    expect(within(week).getByText("직전 7일 0건보다 5건 늘었습니다.")).toBeVisible();
    expect(within(week).getByText("직전 기간이 0건이어서 증감률은 계산하지 않습니다.")).toBeVisible();
    expect(within(week).queryByText(/%/)).toBeNull();
    expect(screen.getByText("직전 30일과 같은 5건입니다. 기간 합계는 같습니다.")).toBeVisible();
  });

  it("shows confirmed zero for both windows as observed counts rather than missing data", () => {
    render(<ReviewChangeSummary view={view(period(7, 0, 0), period(30, 0, 0))} />);
    expect(screen.getAllByText("0건")).toHaveLength(2);
    expect(screen.getByText("직전 7일과 같은 0건입니다. 기간 합계는 같습니다.")).toBeVisible();
    expect(screen.getByText("직전 30일과 같은 0건입니다. 기간 합계는 같습니다.")).toBeVisible();
    expect(screen.queryByText(/NaN|Infinity/)).toBeNull();
  });
});

function mockPage() {
  sessionStorage.clear();
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "me").mockResolvedValue({ kind: "ADMIN", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1", adminGeneration: "2" });
  vi.spyOn(serviceApi, "chatStatus").mockResolvedValue({ available: false, state: "NOT_CONFIGURED", message: "소개 챗봇 준비 중" });
  const current = view();
  vi.spyOn(reviewInsightsApi, "games").mockResolvedValue({ state: "READY", games: [{ appId: current.appId, name: current.gameName!, genres: [], snapshotId: snapshot, asOf: current.asOf!, reviewCount: current.counts.collected, qualityStatus: "EXPERIMENTAL" }], genres: [], message: "합성 자료 목록" });
  vi.spyOn(reviewInsightsApi, "view").mockResolvedValue(current);
  vi.spyOn(reviewInsightsApi, "status").mockResolvedValue({ available: true, state: "READY", message: "질문 가능", questions: [{ id: "SUMMARY", text: "평가 흐름 요약" }], accessPolicy: "ADMIN_REVIEW_INSIGHTS", maxCustomTextLength: 400 });
  const metric = { id: "reviews.test/count", label: "질문에 연결한 작성 수", value: 20, unit: "reviews", denominator: 20 };
  const prepare = (request: InsightContextRequest): InsightPrepared => ({ ...request, answerContextDigest: "f".repeat(64), questionText: "평가 흐름 요약", retrievalPolicy: "synthetic-policy", retrievalMode: "REPRESENTATIVE_SAMPLE", answerable: true, evidence: [excerpt], metrics: [metric], sources: [{ source: "SYNTHETIC_PUBLICATION", state: "READY", from: current.window!.from, to: current.window!.to, observedAt: current.asOf, population: "SYNTHETIC_REVIEWS", metricIds: [metric.id], note: "합성 테스트 자료입니다." }], limitations: [] });
  vi.spyOn(reviewInsightsApi, "context").mockImplementation(async request => prepare(request));
  vi.spyOn(reviewInsightsApi, "answer").mockImplementation(async request => ({ ...request, basis: "GAME_REVIEW_SNAPSHOT", replayed: false, retrievalPolicy: "synthetic-policy", retrievalMode: "REPRESENTATIVE_SAMPLE", sources: prepare(request).sources, summary: "합성 질문의 답변입니다.", observations: [{ text: "질문의 실제 연결 자료를 확인합니다.", evidenceIds: [excerpt.id], metricIds: [metric.id] }], interpretations: [], causeCandidates: [], recommendations: [], limitations: [], metrics: [metric], evidence: [excerpt] }));
  window.history.replaceState({}, "", "/review-insights?appId=570&days=30");
  render(<ServiceApp />);
}

it("connects summary links to the real activity and source sections with keyboard focus", async () => {
  const user = userEvent.setup();
  mockPage();
  const summary = await screen.findByLabelText("리뷰 작성량 변화 요약");
  const activity = screen.getByLabelText("최근 리뷰 작성 현황");
  expect(summary.compareDocumentPosition(activity) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  for (const name of ["최근 작성 현황·수집 범위 확인", "원문 발췌 확인"]) {
    const link = within(summary).getByRole("link", { name });
    const target = document.getElementById(link.getAttribute("href")!.slice(1));
    expect(target).not.toBeNull();
    link.focus();
    await user.keyboard("{Enter}");
    expect(target).toHaveFocus();
  }
  expect(reviewInsightsApi.context).not.toHaveBeenCalled();
  expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});

it("opens and focuses the current question's exact excerpt and metric sources from answer references", async () => {
  const user = userEvent.setup();
  mockPage();
  const question = await screen.findByRole("button", { name: "평가 흐름 요약" });
  await waitFor(() => expect(question).toBeEnabled());
  fireEvent.click(question);
  const paid = await screen.findByRole("button", { name: "준비된 자료로 유료 답변 요청" });
  expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
  fireEvent.click(paid);
  await screen.findByText("합성 질문의 답변입니다.");
  const sources = screen.getByText("이 질문에 선택된 원문과 관측 자료").closest("details")!;
  const links = [screen.getByRole("link", { name: "이 질문의 원문 E/1" }), screen.getByRole("link", { name: /질문에 연결한 작성 수: 20개/ })];
  for (const link of links) {
    sources.open = false;
    const target = document.getElementById(link.getAttribute("href")!.slice(1));
    expect(target?.id).toMatch(/^insight-turn-/);
    expect(sources.contains(target)).toBe(true);
    link.focus();
    await user.keyboard("{Enter}");
    expect(sources.open).toBe(true);
    expect(target).toHaveFocus();
  }
  expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});
