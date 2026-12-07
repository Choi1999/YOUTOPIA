import { ApiError, serviceApi } from "./api";
import { uuid } from "./reviewInsightsApi";

export type LexicalWindow = { from: string; to: string };
export type LexicalTerm = { term: string; reviewCount: number; sharePercent: number;
  previousReviewCount: number | null; previousSharePercent: number | null; newInSample: boolean | null };
export type LexicalDay = { date: string; window: LexicalWindow; reviewCount: number;
  termReviewCount: number | null; completeDay: boolean };
export type LexicalSelection = { appId: number; days: 7 | 30; snapshotId?: string; term?: string | null };
export type ReviewLexicalView = { state: string; appId: number; days: 7 | 30; snapshotId: string | null;
  contextDigest: string | null; asOf: string | null; window: LexicalWindow | null; availableWindow: LexicalWindow | null;
  sourceCoverage: "PARTIAL" | "COMPLETE_FOR_QUERY" | "UNAVAILABLE"; method: string; stopwordPolicy: string;
  modelIndependent: boolean; totalReviews: number; currentReviews: number; currentWindowCovered: boolean;
  previousWindow: LexicalWindow | null; previousWindowCovered: boolean; previousReviews: number | null;
  comparisonState: "BASELINE_UNAVAILABLE" | "EMPTY_BASELINE" | "SAMPLE_COMPARISON";
  terms: LexicalTerm[]; selectedTerm: string | null; daily: LexicalDay[]; limitations: string[]; message: string };

const METHOD = "review-eojeol-incidence-v1", STOPWORD_POLICY = "fixed-korean-general-words-v1";
const DAY = 86400000, KST = 9 * 3600000;
const unavailable = new Set(["NOT_ANALYZED", "NOT_CONFIGURED", "PENDING_CONTRACT", "PERMISSION_UNCONFIRMED",
  "SNAPSHOT_INVALID", "SOURCE_UNAVAILABLE", "SOURCE_ERROR", "LIMIT_EXCEEDED", "NO_DATA"]);
const stopWords = new Set(["게임", "리뷰", "평가", "정말", "너무", "그냥", "하는", "하고", "이거", "저거", "그리고", "하지만",
  "때문에", "있습니다", "합니다", "에서", "으로", "이런", "저런", "관련", "해당", "대한", "것은", "것이",
  "것을", "있는", "없는", "저는", "나는", "이게", "그게", "진짜", "다시", "아주", "매우"]);
const count = (value: unknown): value is number => Number.isSafeInteger(value) && typeof value === "number" && value >= 0 && value <= 5000;
const date = (value: unknown): value is string => typeof value === "string"
  && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z$/.test(value)
  && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 19) === value.slice(0, 19);
const text = (value: unknown, maximum = 4000): value is string => typeof value === "string" && Array.from(value).length <= maximum;
const invalid = (): never => { throw new ApiError(0, "INVALID_RESPONSE"); };
function keys(value: unknown, expected: string[]): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length === expected.length && expected.every(key => Object.hasOwn(value, key)));
}
function window(value: unknown): value is LexicalWindow {
  return keys(value, ["from", "to"]) && date(value.from) && date(value.to) && Date.parse(value.from) < Date.parse(value.to);
}
export function keywordTerm(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string" || value.length > 128) throw new ApiError(400, "INVALID_KEYWORD_QUERY");
  const normalized = value.normalize("NFKC").toLowerCase();
  const length = Array.from(normalized).length;
  if (length < 2 || length > 32 || !/^[\p{Script=Hangul}a-z]+$/u.test(normalized) || stopWords.has(normalized)) {
    throw new ApiError(400, "INVALID_KEYWORD_QUERY");
  }
  return normalized;
}
function validSelection(selection: LexicalSelection) {
  if (!Number.isSafeInteger(selection.appId) || selection.appId < 1 || selection.appId > 4294967295
      || ![7, 30].includes(selection.days) || selection.snapshotId !== undefined && !uuid(selection.snapshotId)) {
    throw new ApiError(400, "INVALID_KEYWORD_QUERY");
  }
  return keywordTerm(selection.term);
}
function percentage(value: unknown, numerator: number, denominator: number) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100
    && denominator > 0 && Math.abs(value - numerator * 100 / denominator) < 0.000001;
}

export function validateReviewLexical(value: unknown, selection: LexicalSelection): ReviewLexicalView {
  const selected = validSelection(selection);
  if (!keys(value, ["state", "appId", "days", "snapshotId", "contextDigest", "asOf", "window", "availableWindow", "sourceCoverage",
    "method", "stopwordPolicy", "modelIndependent", "totalReviews", "currentReviews", "currentWindowCovered", "previousWindow",
    "previousWindowCovered", "previousReviews", "comparisonState", "terms", "selectedTerm", "daily", "limitations", "message"])) return invalid();
  const view = value as unknown as ReviewLexicalView;
  if (view.appId !== selection.appId || view.days !== selection.days
      || selection.snapshotId !== undefined && view.snapshotId?.toLowerCase() !== selection.snapshotId.toLowerCase() || !(view.snapshotId === null || uuid(view.snapshotId))
      || view.selectedTerm !== selected || view.method !== METHOD || view.stopwordPolicy !== STOPWORD_POLICY || view.modelIndependent !== true
      || !count(view.totalReviews) || !count(view.currentReviews) || typeof view.currentWindowCovered !== "boolean"
      || typeof view.previousWindowCovered !== "boolean" || !Array.isArray(view.terms) || view.terms.length > 30
      || !Array.isArray(view.daily) || view.daily.length > view.days + 1 || !Array.isArray(view.limitations)
      || view.limitations.length > 32 || !view.limitations.every(item => text(item)) || !text(view.message)) return invalid();
  if (view.sourceCoverage === "UNAVAILABLE") {
    if (!unavailable.has(view.state) || view.contextDigest !== null || view.asOf !== null || view.window !== null
        || view.availableWindow !== null || view.previousWindow !== null || view.totalReviews !== 0 || view.currentReviews !== 0
        || view.currentWindowCovered || view.previousWindowCovered || view.previousReviews !== null
        || view.comparisonState !== "BASELINE_UNAVAILABLE" || view.terms.length || view.daily.length) return invalid();
    return view;
  }
  if (!["PARTIAL", "COMPLETE_FOR_QUERY"].includes(view.sourceCoverage) || !["READY", "NO_DATA"].includes(view.state)
      || !uuid(view.snapshotId) || typeof view.contextDigest !== "string" || !/^[0-9a-f]{64}$/.test(view.contextDigest)
      || !date(view.asOf) || !window(view.window) || !window(view.availableWindow) || !window(view.previousWindow)
      || view.currentReviews > view.totalReviews || view.state !== (view.currentReviews === 0 ? "NO_DATA" : "READY")) return invalid();
  const to = Date.parse(view.window.to), availableFrom = Date.parse(view.availableWindow.from);
  const requestedFrom = to - view.days * DAY;
  if (Date.parse(view.asOf) < to || Date.parse(view.availableWindow.to) !== to
      || Date.parse(view.window.from) !== Math.max(availableFrom, requestedFrom)
      || view.currentWindowCovered !== (availableFrom <= requestedFrom)
      || Date.parse(view.previousWindow.from) !== requestedFrom - view.days * DAY
      || Date.parse(view.previousWindow.to) !== requestedFrom
      || view.previousWindowCovered !== (Date.parse(view.previousWindow.from) >= availableFrom)) return invalid();
  const previousKnown = view.previousWindowCovered;
  if (previousKnown ? !count(view.previousReviews) || view.currentReviews + view.previousReviews > view.totalReviews : view.previousReviews !== null) return invalid();
  const comparison = !previousKnown ? "BASELINE_UNAVAILABLE" : view.previousReviews === 0 ? "EMPTY_BASELINE" : "SAMPLE_COMPARISON";
  if (view.comparisonState !== comparison) return invalid();
  let previousTerm: LexicalTerm | undefined;
  const seen = new Set<string>();
  for (const term of view.terms) {
    if (!keys(term, ["term", "reviewCount", "sharePercent", "previousReviewCount", "previousSharePercent", "newInSample"])) return invalid();
    try { if (keywordTerm(term.term) !== term.term) return invalid(); } catch { return invalid(); }
    if (seen.has(term.term) || !count(term.reviewCount) || term.reviewCount < 1 || term.reviewCount > view.currentReviews
        || !percentage(term.sharePercent, term.reviewCount, view.currentReviews)
        || previousTerm && (previousTerm.reviewCount < term.reviewCount
          || previousTerm.reviewCount === term.reviewCount && previousTerm.term > term.term)) return invalid();
    if (!previousKnown) {
      if (term.previousReviewCount !== null || term.previousSharePercent !== null || term.newInSample !== null) return invalid();
    } else {
      if (!count(term.previousReviewCount) || term.previousReviewCount > view.previousReviews!) return invalid();
      if (view.previousReviews === 0) {
        if (term.previousReviewCount !== 0 || term.previousSharePercent !== null || term.newInSample !== null) return invalid();
      } else if (!percentage(term.previousSharePercent, term.previousReviewCount, view.previousReviews!)
          || term.newInSample !== (term.previousReviewCount === 0)) return invalid();
    }
    seen.add(term.term); previousTerm = term;
  }
  let end = Date.parse(view.window.from), currentTotal = 0, termTotal = 0;
  for (const day of view.daily) {
    if (!keys(day, ["date", "window", "reviewCount", "termReviewCount", "completeDay"])
        || !text(day.date, 10) || !/^\d{4}-\d{2}-\d{2}$/.test(day.date) || !window(day.window)
        || !count(day.reviewCount) || typeof day.completeDay !== "boolean") return invalid();
    const midnight = Date.parse(day.date + "T00:00:00+09:00");
    if (!Number.isFinite(midnight) || new Date(midnight + KST).toISOString().slice(0, 10) !== day.date
        || Date.parse(day.window.from) !== Math.max(midnight, Date.parse(view.window.from))
        || Date.parse(day.window.to) !== Math.min(midnight + DAY, to) || Date.parse(day.window.from) !== end
        || day.completeDay !== (Date.parse(day.window.from) === midnight && Date.parse(day.window.to) === midnight + DAY)
        || (selected === null ? day.termReviewCount !== null : !count(day.termReviewCount) || day.termReviewCount > day.reviewCount)) return invalid();
    end = Date.parse(day.window.to); currentTotal += day.reviewCount; termTotal += day.termReviewCount ?? 0;
  }
  if (!view.daily.length || end !== to || currentTotal !== view.currentReviews
      || selected !== null && view.terms.some(term => term.term === selected && term.reviewCount !== termTotal)) return invalid();
  return view;
}

export const reviewLexicalApi = {
  async view(selection: LexicalSelection, signal?: AbortSignal) {
    const term = validSelection(selection);
    const params = new URLSearchParams({ days: String(selection.days), ...(selection.snapshotId ? { snapshotId: selection.snapshotId } : {}), ...(term ? { term } : {}) });
    const value = await serviceApi.request<unknown>(`/api/v1/review-insights/games/${selection.appId}/keywords?${params}`, { signal });
    return validateReviewLexical(value, { ...selection, term });
  },
};
