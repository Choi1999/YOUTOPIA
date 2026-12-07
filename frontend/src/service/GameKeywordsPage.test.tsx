import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router-dom";
import { GameKeywordsPanel } from "./GameKeywordsPage";
import { ServiceSessionContext } from "./SessionProvider";
import { ApiError, serviceApi } from "./api";
import { keywordTerm, reviewLexicalApi, validateReviewLexical, type ReviewLexicalView } from "./reviewLexicalApi";

const DAY = 86400000, KST = 9 * 3600000;
const snapshot = "11111111-1111-4111-8111-111111111111";
const cutoff = Date.parse("2026-11-30T15:00:00Z");
function fixture(options: { selected?: string | null; availableDays?: number; days?: 7 | 30; previous?: number; empty?: boolean } = {}): ReviewLexicalView {
  const days = options.days ?? 7, availableDays = options.availableDays ?? 30;
  const from = cutoff - Math.min(days, availableDays) * DAY;
  const previousKnown = availableDays >= days * 2, prior = previousKnown ? options.previous ?? 2 : null;
  const current = options.empty ? 0 : 4, selected = options.selected ?? null;
  const daily = Array.from({ length: Math.min(days, availableDays) }, (_, index) => {
    const first = index === 0, last = index === Math.min(days, availableDays) - 1;
    return { date: new Date(from + index * DAY + KST).toISOString().slice(0, 10),
      window: { from: new Date(from + index * DAY).toISOString(), to: new Date(from + (index + 1) * DAY).toISOString() },
      reviewCount: current === 0 ? 0 : (first ? 2 : 0) + (last ? 2 : 0),
      termReviewCount: selected === null ? null : current === 0 ? 0 : selected === "음악" ? Number(first) + Number(last) : selected === "조작" ? Number(last) : 0,
      completeDay: true };
  });
  return { state: current === 0 ? "NO_DATA" : "READY", appId: 570, days, snapshotId: snapshot, contextDigest: "a".repeat(64),
    asOf: new Date(cutoff + 60000).toISOString(), window: { from: new Date(from).toISOString(), to: new Date(cutoff).toISOString() },
    availableWindow: { from: new Date(cutoff - availableDays * DAY).toISOString(), to: new Date(cutoff).toISOString() },
    sourceCoverage: "PARTIAL", method: "review-eojeol-incidence-v1", stopwordPolicy: "fixed-korean-general-words-v1", modelIndependent: true,
    totalReviews: current + (prior ?? 0) + (availableDays > days * 2 ? 4 : 0), currentReviews: current,
    currentWindowCovered: availableDays >= days,
    previousWindow: { from: new Date(cutoff - days * 2 * DAY).toISOString(), to: new Date(cutoff - days * DAY).toISOString() },
    previousWindowCovered: previousKnown, previousReviews: prior,
    comparisonState: !previousKnown ? "BASELINE_UNAVAILABLE" : prior === 0 ? "EMPTY_BASELINE" : "SAMPLE_COMPARISON",
    terms: current === 0 ? [] : [
      { term: "음악", reviewCount: 2, sharePercent: 50, previousReviewCount: prior === null ? null : prior === 0 ? 0 : 1,
        previousSharePercent: prior === null || prior === 0 ? null : 100 / prior, newInSample: prior === null || prior === 0 ? null : false },
      { term: "조작", reviewCount: 1, sharePercent: 25, previousReviewCount: prior === null ? null : 0,
        previousSharePercent: prior === null || prior === 0 ? null : 0, newInSample: prior === null || prior === 0 ? null : true },
    ], selectedTerm: selected, daily, limitations: ["합성 표본입니다. 모델 판독 결과와 무관한 원문 어절 등장 수입니다."], message: "합성 어절 집계" };
}
function unavailable(state = "NOT_CONFIGURED"): ReviewLexicalView {
  return { state, appId: 570, days: 7, snapshotId: null, contextDigest: null, asOf: null, window: null,
    availableWindow: null, sourceCoverage: "UNAVAILABLE", method: "review-eojeol-incidence-v1", stopwordPolicy: "fixed-korean-general-words-v1",
    modelIndependent: true, totalReviews: 0, currentReviews: 0, currentWindowCovered: false,
    previousWindow: null, previousWindowCovered: false, previousReviews: null, comparisonState: "BASELINE_UNAVAILABLE",
    terms: [], selectedTerm: null, daily: [], limitations: [], message: "원천 미제공" };
}
function copy<T>(value: T): T { return JSON.parse(JSON.stringify(value)); }
function RouteProbe() {
  const location = useLocation();
  return <output data-testid="keyword-location">{JSON.stringify({ search: location.search, state: location.state })}</output>;
}
function Wrapper({ search = "?days=7", state = null, appId = 570, days = 7, snapshotId, term, onTermChange }: {
  search?: string; state?: unknown; appId?: number; days?: 7 | 30; snapshotId?: string; term?: string | null;
  onTermChange?: (term: string | null, snapshotId?: string) => void;
}) {
  return <MemoryRouter initialEntries={[{ pathname: "/games/steam:570/keywords", search, state }]}>
    <ServiceSessionContext.Provider value={{ status: "guest", identity: null, generation: 1,
      refresh: async () => {}, login: async () => {}, logout: async () => {} }}>
      <GameKeywordsPanel appId={appId} days={days} snapshotId={snapshotId} term={term} onTermChange={onTermChange} /><RouteProbe />
    </ServiceSessionContext.Provider>
  </MemoryRouter>;
}
beforeEach(() => {
  vi.spyOn(serviceApi, "request").mockImplementation(async (path) => {
    const params = new URL(path, "https://synthetic.invalid").searchParams;
    return fixture({ selected: params.get("term"), days: Number(params.get("days")) as 7 | 30 });
  });
});
afterEach(() => vi.restoreAllMocks());

it("accepts model-independent partial-source incidence with exact denominators and KST daily scope", () => {
  const view = fixture({ selected: "음악" });
  expect(validateReviewLexical(view, { appId: 570, days: 7, snapshotId: snapshot, term: "음악" })).toBe(view);
  expect(view.terms[0].sharePercent).toBe(50);
  expect(view.daily.reduce((total, day) => total + day.termReviewCount!, 0)).toBe(2);
  expect(validateReviewLexical(fixture({ days: 30 }), { appId: 570, days: 30 })).toBeTruthy();
  expect(validateReviewLexical(unavailable("NO_DATA"), { appId: 570, days: 7 }).sourceCoverage).toBe("UNAVAILABLE");
});

it("rejects mismatched game, period, immutable snapshot, selected term and method policies", () => {
  for (const changes of [
    { appId: 730 }, { days: 30 }, { snapshotId: "22222222-2222-4222-8222-222222222222" },
    { selectedTerm: "조작" }, { method: "synthetic-semantic-model" }, { stopwordPolicy: "changed-policy" }, { modelIndependent: false },
    { contextDigest: "invalid" }, { sourceCoverage: "UNKNOWN" },
  ]) {
    expect(() => validateReviewLexical({ ...fixture({ selected: "음악" }), ...changes }, { appId: 570, days: 7, snapshotId: snapshot, term: "음악" })).toThrow(ApiError);
  }
});

it("rejects incorrect incidence shares, previous-sample claims and daily createdAt boundaries", () => {
  const selection = { appId: 570, days: 7 as const, term: "음악" };
  const changes: ((view: ReviewLexicalView) => void)[] = [
    view => { view.terms[0].sharePercent = 99; },
    view => { view.terms[0].reviewCount = 5; },
    view => { view.terms[1].newInSample = false; },
    view => { view.terms[0].previousSharePercent = 99; },
    view => { view.daily[0].reviewCount += 1; },
    view => { view.daily[0].termReviewCount = 5; },
    view => { view.daily[0].window.from = "2026-11-23T00:00:00Z"; },
    view => { view.daily[0].date = "2026-02-30"; },
    view => { view.daily[0].completeDay = false; },
    view => { view.daily[1] = view.daily[0]; },
    view => { view.terms.push({ ...view.terms[0] }); },
    view => { (view.terms[0] as unknown as Record<string, unknown>).text = "forbidden synthetic source body"; },
  ];
  for (const change of changes) {
    const view = copy(fixture({ selected: "음악" })); change(view);
    expect(() => validateReviewLexical(view, selection)).toThrow(ApiError);
  }
  const unknown = fixture({ availableDays: 3 }); unknown.terms[0].previousReviewCount = 0;
  expect(() => validateReviewLexical(unknown, { appId: 570, days: 7 })).toThrow(ApiError);
  const empty = fixture({ previous: 0 }); empty.terms[0].newInSample = true;
  expect(() => validateReviewLexical(empty, { appId: 570, days: 7 })).toThrow(ApiError);
});

it("bounds literal query values before HTTP and normalizes a detection-independent selection copy", async () => {
  for (const term of [".*", "음악 조작", "<script>alert(1)</script>", "긴".repeat(33), "123", "게임", ""]) {
    await expect(reviewLexicalApi.view({ appId: 570, days: 7, term })).rejects.toMatchObject({ status: 400 });
  }
  await expect(reviewLexicalApi.view({ appId: 0, days: 7 })).rejects.toMatchObject({ status: 400 });
  await expect(reviewLexicalApi.view({ appId: 570, days: 7, snapshotId: "../private" })).rejects.toMatchObject({ status: 400 });
  expect(serviceApi.request).not.toHaveBeenCalled();
  expect(keywordTerm("ＢＧＭ")).toBe("bgm");
  const cancel = new AbortController();
  await reviewLexicalApi.view({ appId: 570, days: 7, snapshotId: snapshot, term: "ＢＧＭ" }, cancel.signal);
  expect(serviceApi.request).toHaveBeenCalledExactlyOnceWith(`/api/v1/review-insights/games/570/keywords?days=7&snapshotId=${snapshot}&term=bgm`, { signal: cancel.signal });
});

it("renders occurrence ratios and actual daily data without turning sample novelty into sentiment or importance", async () => {
  render(<Wrapper />);
  const table = await screen.findByRole("table", { name: "같은 기간 원문 리뷰를 분모로 한 어절별 등장 비율" });
  expect(within(table).getByRole("row", { name: /음악 2개 50% 1개 50% 이전 표본에도 등장/ })).toBeVisible();
  expect(within(table).getByRole("row", { name: /조작 1개 25% 0개 0% 이전 표본 미등장/ })).toBeVisible();
  expect(screen.getByText(/일부 수집 표본/)).toBeVisible();
  expect(screen.getByText(/판독 성공·실패·보류·빈 예측과 관계없이/)).toBeVisible();
  expect(screen.getByRole("img", { name: "일별 리뷰 작성 수와 선택 어절 등장 수" })).toBeVisible();
  expect(screen.queryByText("신규 키워드")).toBeNull();
  expect(vi.mocked(serviceApi.request).mock.calls.every(([path, options]) => path.includes("/keywords?") && !options?.method)).toBe(true);
});

it("pins the verified snapshot when a term changes and preserves only bounded route state", async () => {
  const safe = { returnTo: "/games?q=synthetic&page=2", resultPosition: 3, reviewAppId: 570, reviewSnapshotId: snapshot };
  render(<Wrapper search="?days=7&keep=scope" state={{ ...safe, password: "synthetic-private-canary", nested: { unsafe: true } }} />);
  fireEvent.click(await screen.findByRole("button", { name: "음악" }));
  await waitFor(() => expect(screen.getByTestId("keyword-location")).toHaveTextContent("keywordTerm"));
  const route = JSON.parse(screen.getByTestId("keyword-location").textContent!);
  const params = new URLSearchParams(route.search);
  expect(params.get("keywordTerm")).toBe("음악"); expect(params.get("snapshotId")).toBe(snapshot);
  expect(params.get("days")).toBe("7"); expect(route.state).toEqual(safe);
  await waitFor(() => expect(screen.getByRole("button", { name: "음악" })).toHaveAttribute("aria-pressed", "true"));
  expect(vi.mocked(serviceApi.request).mock.calls.at(-1)?.[0]).toContain("snapshotId=" + snapshot);
  fireEvent.click(screen.getByRole("button", { name: "어절 선택 지우기" }));
  await waitFor(() => {
    const current = JSON.parse(screen.getByTestId("keyword-location").textContent!);
    expect(new URLSearchParams(current.search).has("keywordTerm")).toBe(false);
    expect(new URLSearchParams(current.search).get("snapshotId")).toBe(snapshot);
  });
});

it("passes verified cohort identity to a controlled parent and ignores a late previous-term response", async () => {
  const onTermChange = vi.fn();
  const current = render(<Wrapper term={null} onTermChange={onTermChange} snapshotId={snapshot} />);
  fireEvent.click(await screen.findByRole("button", { name: "음악" }));
  expect(onTermChange).toHaveBeenCalledWith("음악", snapshot);
  let finish!: (value: ReviewLexicalView) => void;
  vi.mocked(serviceApi.request).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  current.rerender(<Wrapper term="음악" onTermChange={onTermChange} snapshotId={snapshot} />);
  await waitFor(() => expect(vi.mocked(serviceApi.request).mock.calls.at(-1)?.[0]).toContain("term="));
  const olderSignal = vi.mocked(serviceApi.request).mock.calls.at(-1)?.[1]?.signal as AbortSignal;
  current.rerender(<Wrapper term="조작" onTermChange={onTermChange} snapshotId={snapshot} />);
  await waitFor(() => expect(screen.getByRole("button", { name: "조작" })).toHaveAttribute("aria-pressed", "true"));
  expect(olderSignal.aborted).toBe(true);
  await act(async () => { finish(fixture({ selected: "음악" })); await Promise.resolve(); });
  expect(screen.getByRole("button", { name: "조작" })).toHaveAttribute("aria-pressed", "true");
});

it("keeps missing prior scope unknown and an available zero baseline distinct", async () => {
  vi.mocked(serviceApi.request).mockResolvedValue(fixture({ availableDays: 3 }));
  const current = render(<Wrapper />);
  const table = await screen.findByRole("table", { name: "같은 기간 원문 리뷰를 분모로 한 어절별 등장 비율" });
  expect(within(table).getAllByText("미제공")).toHaveLength(4);
  expect(screen.getByText(/요청한 7일 중 보관된 기간만/)).toBeVisible();
  expect(screen.getByText(/이전 기간이 보관 범위에 없어/)).toBeVisible();
  current.unmount();
  vi.mocked(serviceApi.request).mockResolvedValue(fixture({ previous: 0 }));
  render(<Wrapper />);
  expect(await screen.findByText(/보관된 이전 표본은 0개/)).toBeVisible();
  expect(screen.getAllByText("판단하지 않음")).toHaveLength(2);
});

it("keeps unavailable placeholders hidden while a known no-data period exposes actual zero counts", async () => {
  vi.mocked(serviceApi.request).mockResolvedValue(unavailable("LIMIT_EXCEEDED"));
  const current = render(<Wrapper />);
  expect(await screen.findByText(/어절 종류 한도를 초과해/)).toBeVisible();
  expect(screen.queryByText("0개")).toBeNull(); expect(screen.queryByRole("table")).toBeNull();
  current.unmount(); vi.mocked(serviceApi.request).mockResolvedValue(fixture({ empty: true }));
  render(<Wrapper />);
  expect(await screen.findByText(/현재 기간에 작성된 원문 리뷰가 0개/)).toBeVisible();
  expect(screen.getByRole("table", { name: "작성일별 집계 상세 · KST" })).toBeVisible();
});

it("renders untrusted notes as literal text and refuses script-shaped URL terms without HTTP", async () => {
  const injected = '<img src="https://synthetic.invalid/pixel" onerror="alert(1)"> [보기](javascript:alert(1))';
  vi.mocked(serviceApi.request).mockResolvedValue({ ...fixture(), limitations: [injected] });
  const current = render(<Wrapper />);
  const note = await screen.findByText(injected);
  expect(note.querySelector("img,a,script,iframe")).toBeNull();
  expect(document.querySelector('[src="https://synthetic.invalid/pixel"]')).toBeNull();
  current.unmount(); vi.mocked(serviceApi.request).mockClear();
  render(<Wrapper search={"?keywordTerm=" + encodeURIComponent("<script>alert(1)</script>")} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("한글·영문 2~32자");
  expect(serviceApi.request).not.toHaveBeenCalled();
});
