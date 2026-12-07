import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, serviceApi } from "./api";
import { ReviewActivityPanel } from "./ReviewActivityPanel";
import { ServiceSessionContext } from "./SessionProvider";
import { reviewActivityApi, validateReviewActivity, type ReviewActivityView, type ReviewCoverage } from "./reviewActivityApi";

const DAY = 86400000, KST = 9 * 3600000;
const cutoff = Date.parse("2026-12-07T02:00:00Z"), iso = (value: number) => new Date(value).toISOString();
type Options = { appId?: number; days?: 7 | 30; coverage?: ReviewCoverage; zero?: boolean; baselineZero?: boolean };

/** Invented counts and dates only. No corpus, model, live DB or provider. */
function fixture({ appId = 10, days = 7, coverage = "COMPLETE_FOR_QUERY", zero = false, baselineZero = false }: Options = {}): ReviewActivityView {
  const known = coverage !== "UNAVAILABLE", current = known ? zero ? 0 : 3 : null;
  const previous = known ? baselineZero || zero ? 0 : 1 : null;
  const monthCount = known ? zero ? 0 : baselineZero ? 3 : 4 : null;
  const periods: ReviewActivityView["periods"] = [7, 30].map(period => ({
    days: period as 7 | 30,
    currentWindow: { from: iso(cutoff - period * DAY), to: iso(cutoff) },
    previousWindow: { from: iso(cutoff - 2 * period * DAY), to: iso(cutoff - period * DAY) },
    currentObserved: period === 7 ? current : monthCount, previousObserved: previous, currentCoverage: coverage, previousCoverage: coverage,
    comparisonState: coverage === "COMPLETE_FOR_QUERY" ? previous === 0 ? "ZERO_BASELINE" : "READY"
      : coverage === "PARTIAL" ? "COVERAGE_INSUFFICIENT" : "UNAVAILABLE",
    changeCount: coverage === "COMPLETE_FOR_QUERY" ? (period === 7 ? current! : monthCount!) - previous! : null,
    changePercent: coverage === "COMPLETE_FOR_QUERY" && previous! > 0 ? ((period === 7 ? current! : monthCount!) - previous!) * 100 / previous! : null,
  }));
  const daily: ReviewActivityView["daily"] = [], start = cutoff - days * DAY;
  for (let midnight = Math.floor((start + KST) / DAY) * DAY - KST; midnight < cutoff; midnight += DAY) {
    const from = Math.max(start, midnight), to = Math.min(cutoff, midnight + DAY);
    daily.push({ date: iso(midnight + KST).slice(0, 10), window: { from: iso(from), to: iso(to) },
      count: known ? zero ? 0 : daily.length === 0 ? days === 7 ? 3 : monthCount : 0 : null, coverage,
      completeDay: from === midnight && to === midnight + DAY });
  }
  return { state: coverage === "COMPLETE_FOR_QUERY" ? "READY" : coverage === "PARTIAL" ? "PARTIAL" : "NO_DATA",
    appId, days, asOf: iso(cutoff), lastCollectedAt: "2026-12-07T01:00:00Z", timeBasis: "REVIEW_CREATED_AT", timezone: "Asia/Seoul",
    periods, daily, limitations: ["합성 관측 지표이며 모델 판독과 독립적입니다."] };
}
const session = { status: "guest" as const, identity: null, generation: 1,
  refresh: async () => {}, login: async () => {}, logout: async () => {} };
function panel(appId = 10, days: 7 | 30 = 7) {
  return <ServiceSessionContext.Provider value={session}><ReviewActivityPanel appId={appId} days={days} /></ServiceSessionContext.Provider>;
}
afterEach(() => { vi.restoreAllMocks(); });

describe("publication count response contract", () => {
  it("accepts two arbitrary games and complete, partial and missing source populations", () => {
    for (const appId of [10, 427520]) for (const coverage of ["COMPLETE_FOR_QUERY", "PARTIAL", "UNAVAILABLE"] as const) {
      const view = fixture({ appId, coverage });
      expect(validateReviewActivity(view, appId, 7)).toBe(view);
    }
  });

  it("keeps a confirmed zero and zero-baseline percentage distinct from missing observations", () => {
    const zero = fixture({ zero: true }), base = fixture({ baselineZero: true }), unknown = fixture({ coverage: "UNAVAILABLE" });
    for (const value of [zero, base, unknown]) expect(validateReviewActivity(value, 10, 7)).toBe(value);
    expect(zero.periods[0]).toMatchObject({ currentObserved: 0, changeCount: 0, changePercent: null });
    expect(base.periods[0]).toMatchObject({ currentObserved: 3, previousObserved: 0, changeCount: 3, changePercent: null });
    expect(unknown.periods[0].currentObserved).toBeNull();
  });

  it("accepts infrastructure states only without invented measurements", () => {
    const view: ReviewActivityView = { ...fixture(), state: "NOT_CONFIGURED", periods: [], daily: [], lastCollectedAt: null };
    expect(validateReviewActivity(view, 10, 7)).toBe(view);
    expect(() => validateReviewActivity({ ...view, periods: fixture().periods }, 10, 7)).toThrow(ApiError);
  });

  it("rejects cross-game or cross-period responses, invalid counts and unsupported growth claims", () => {
    const changes: ((view: ReviewActivityView) => void)[] = [
      view => { view.appId = 427520; }, view => { view.days = 30; },
      view => { view.periods[0].currentObserved = Number.NaN; },
      view => { view.periods[0].currentObserved = Number.POSITIVE_INFINITY; },
      view => { view.periods[0].currentObserved = Number.MAX_SAFE_INTEGER + 1; },
      view => { view.periods[0].currentObserved = -1; },
      view => { view.periods[0].changeCount = 4; }, view => { view.periods[0].changePercent = 300; },
      view => { view.periods[1].currentObserved = 2; view.periods[1].changeCount = 1; view.periods[1].changePercent = 100; },
      view => { view.daily[0].date = "2026-11-31"; }, view => { view.daily[0].count = 5; },
      view => { view.daily.splice(1, 1); }, view => { view.daily[0].completeDay = true; },
      view => { view.periods[0].currentWindow.to = iso(cutoff + DAY); },
      view => { view.lastCollectedAt = iso(cutoff + 1); },
      view => { view.asOf = "2026-02-31T02:00:00Z"; },
    ];
    for (const change of changes) { const view = fixture(); change(view); expect(() => validateReviewActivity(view, 10, 7)).toThrow(ApiError); }
    const partial = fixture({ coverage: "PARTIAL" }); partial.periods[0].changePercent = 200;
    expect(() => validateReviewActivity(partial, 10, 7)).toThrow(ApiError);
    const missing = fixture({ coverage: "UNAVAILABLE" }); missing.periods[0].currentObserved = 0;
    expect(() => validateReviewActivity(missing, 10, 7)).toThrow(ApiError);
    const zero = fixture({ baselineZero: true }); zero.periods[0].changePercent = 0;
    expect(() => validateReviewActivity(zero, 10, 7)).toThrow(ApiError);
  });

  it("requests only the selected application's free same-origin aggregate endpoint", async () => {
    const request = vi.spyOn(serviceApi, "request").mockResolvedValue(fixture({ appId: 427520, days: 30 }));
    const cancel = new AbortController();
    await reviewActivityApi.view(427520, 30, cancel.signal);
    expect(request).toHaveBeenCalledWith("/api/v1/review-activity/games/427520?days=30", { signal: cancel.signal });
    await expect(reviewActivityApi.view(0, 7)).rejects.toThrow(ApiError);
    expect(request).toHaveBeenCalledTimes(1);
  });
});

describe("game detail publication indicators", () => {
  it("shows counts, comparison scope, KST buckets and source freshness without a model result", async () => {
    vi.spyOn(reviewActivityApi, "view").mockResolvedValue(fixture());
    render(panel());
    const week = await screen.findByLabelText("최근 7일 리뷰 수 지표");
    expect(within(week).getByText("3개")).toBeVisible();
    expect(within(week).getByText("증감: +2개 · 증감률: +200%")).toBeVisible();
    expect(screen.getByText(/모델 분석이 완료되지 않은 리뷰도/)).toBeVisible();
    expect(screen.getByText(/조회 기준.*최근 수집/)).toBeVisible();
    expect(screen.getByRole("img", { name: "게임별 일별 작성 리뷰 수 (KST)" })).toBeVisible();
    expect(screen.getByText(/2026-11-30: 3개/)).toBeInTheDocument();
  });

  it("distinguishes query-complete zero from sample zero and absent collection data", async () => {
    const request = vi.spyOn(reviewActivityApi, "view").mockResolvedValue(fixture({ zero: true }));
    const rendered = render(panel());
    const week = await screen.findByLabelText("최근 7일 리뷰 수 지표");
    expect(within(week).getByText("0개")).toBeVisible();
    expect(within(week).getByText("조회 조건 안에서 확인된 0개입니다.")).toBeVisible();
    request.mockResolvedValue(fixture({ appId: 427520, coverage: "PARTIAL", zero: true }));
    rendered.rerender(panel(427520));
    await screen.findAllByText(/확보된 표본에서 0개입니다/);
    expect(within(screen.getByLabelText("최근 7일 리뷰 수 지표")).getByText("증감: 미제공 · 증감률: 미제공")).toBeVisible();
    request.mockResolvedValue(fixture({ appId: 620, coverage: "UNAVAILABLE" }));
    rendered.rerender(panel(620));
    await screen.findByText(/선택 기간의 수집 자료가 없습니다/);
    expect(within(screen.getByLabelText("최근 7일 리뷰 수 지표")).getByText("미제공")).toBeVisible();
    expect(screen.queryByText("0개")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("hides stale game/period responses and cancels their requests", async () => {
    let resolve!: (value: ReviewActivityView) => void;
    const request = vi.spyOn(reviewActivityApi, "view").mockImplementationOnce(() => new Promise(done => { resolve = done; }))
      .mockResolvedValue(fixture({ appId: 427520, days: 30, zero: true }));
    const rendered = render(panel());
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const signal = request.mock.calls[0][2]!;
    rendered.rerender(panel(427520, 30));
    await screen.findAllByText("조회 조건 안에서 확인된 0개입니다.");
    expect(signal.aborted).toBe(true);
    await act(async () => resolve(fixture()));
    expect(screen.queryByText("3개")).toBeNull();
    expect(request.mock.calls.at(-1)?.slice(0, 2)).toEqual([427520, 30]);
  });

  it("keeps lookup errors retryable without manufacturing zero counts", async () => {
    const request = vi.spyOn(reviewActivityApi, "view").mockRejectedValueOnce(new ApiError(503, "SOURCE_UNAVAILABLE"))
      .mockResolvedValue(fixture({ appId: 427520 }));
    render(panel(427520));
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByText("0개")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
    await screen.findByLabelText("최근 7일 리뷰 수 지표");
    expect(request).toHaveBeenCalledTimes(2);
  });
});
