import { ApiError, serviceApi } from "./api";

export type ReviewCoverage = "COMPLETE_FOR_QUERY" | "PARTIAL" | "UNAVAILABLE";
export type ReviewActivityWindow = { from: string; to: string };
export type ReviewActivityPeriod = {
  days: 7 | 30;
  currentWindow: ReviewActivityWindow;
  previousWindow: ReviewActivityWindow;
  currentObserved: number | null;
  previousObserved: number | null;
  currentCoverage: ReviewCoverage;
  previousCoverage: ReviewCoverage;
  comparisonState: "READY" | "ZERO_BASELINE" | "COVERAGE_INSUFFICIENT" | "UNAVAILABLE";
  changeCount: number | null;
  changePercent: number | null;
};
export type ReviewActivityDay = {
  date: string;
  window: ReviewActivityWindow;
  count: number | null;
  coverage: ReviewCoverage;
  completeDay: boolean;
};
export type ReviewActivityView = {
  state: "NOT_CONFIGURED" | "PENDING_CONTRACT" | "PERMISSION_UNCONFIRMED" | "SOURCE_UNAVAILABLE" | "NO_DATA" | "PARTIAL" | "READY";
  appId: number;
  days: 7 | 30;
  asOf: string;
  lastCollectedAt: string | null;
  timeBasis: "REVIEW_CREATED_AT";
  timezone: "Asia/Seoul";
  periods: ReviewActivityPeriod[];
  daily: ReviewActivityDay[];
  limitations: string[];
};

const DAY = 86400000;
const KST = 9 * 3600000;
const unavailableStates = new Set(["NOT_CONFIGURED", "PENDING_CONTRACT", "PERMISSION_UNCONFIRMED", "SOURCE_UNAVAILABLE"]);
const coverageStates = new Set(["COMPLETE_FOR_QUERY", "PARTIAL", "UNAVAILABLE"]);
const invalid = (): never => { throw new ApiError(0, "INVALID_RESPONSE"); };
const count = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
const instant = (value: unknown): value is string => typeof value === "string"
  && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z$/.test(value) && Number.isFinite(Date.parse(value))
  && new Date(value).toISOString().slice(0, 19) === value.slice(0, 19);
function window(value: unknown): value is ReviewActivityWindow {
  if (!value || typeof value !== "object") return false;
  const result = value as ReviewActivityWindow;
  return instant(result.from) && instant(result.to) && Date.parse(result.from) < Date.parse(result.to);
}
function coveredCount(value: unknown, coverage: unknown) {
  return typeof coverage === "string" && coverageStates.has(coverage)
    && (coverage === "UNAVAILABLE" ? value === null : count(value));
}

/** Only server-owned publication counts are accepted; a different game or scope cannot reuse this panel. */
export function validateReviewActivity(value: unknown, appId: number, days: 7 | 30): ReviewActivityView {
  if (!value || typeof value !== "object") return invalid();
  const view = value as ReviewActivityView;
  if (view.appId !== appId || view.days !== days || !instant(view.asOf)
    || view.timeBasis !== "REVIEW_CREATED_AT" || view.timezone !== "Asia/Seoul"
    || !(view.lastCollectedAt === null || instant(view.lastCollectedAt) && Date.parse(view.lastCollectedAt) <= Date.parse(view.asOf))
    || !Array.isArray(view.periods) || !Array.isArray(view.daily) || !Array.isArray(view.limitations)
    || view.limitations.length > 32 || !view.limitations.every(item => typeof item === "string" && item.length <= 4000)) return invalid();
  if (unavailableStates.has(view.state)) {
    if (view.periods.length || view.daily.length || view.lastCollectedAt !== null) return invalid();
    return view;
  }
  if (!["READY", "PARTIAL", "NO_DATA"].includes(view.state) || view.periods.length !== 2
    || new Set(view.periods.map(period => period?.days)).size !== 2 || view.daily.length > 32) return invalid();
  const cutoff = Date.parse(view.asOf);
  for (const period of view.periods) {
    if (!period || ![7, 30].includes(period.days) || !window(period.currentWindow) || !window(period.previousWindow)
      || Date.parse(period.currentWindow.to) !== cutoff || Date.parse(period.currentWindow.from) !== cutoff - period.days * DAY
      || Date.parse(period.previousWindow.to) !== Date.parse(period.currentWindow.from)
      || Date.parse(period.previousWindow.from) !== cutoff - 2 * period.days * DAY
      || !coveredCount(period.currentObserved, period.currentCoverage)
      || !coveredCount(period.previousObserved, period.previousCoverage)) return invalid();
    const comparable = period.currentCoverage === "COMPLETE_FOR_QUERY" && period.previousCoverage === "COMPLETE_FOR_QUERY";
    const expected = comparable ? period.previousObserved === 0 ? "ZERO_BASELINE" : "READY"
      : period.currentCoverage === "UNAVAILABLE" && period.previousCoverage === "UNAVAILABLE" ? "UNAVAILABLE" : "COVERAGE_INSUFFICIENT";
    if (period.comparisonState !== expected) return invalid();
    if (!comparable) {
      if (period.changeCount !== null || period.changePercent !== null) return invalid();
    } else {
      const difference = period.currentObserved! - period.previousObserved!;
      if (!Number.isSafeInteger(period.changeCount) || period.changeCount !== difference) return invalid();
      if (period.previousObserved === 0) {
        if (period.changePercent !== null) return invalid();
      } else if (typeof period.changePercent !== "number" || !Number.isFinite(period.changePercent)
        || Math.abs(period.changePercent - difference * 100 / period.previousObserved!) > 0.000001) return invalid();
    }
  }
  const selected = view.periods.find(period => period.days === days);
  if (!selected) return invalid();
  const week = view.periods.find(period => period.days === 7)!;
  const month = view.periods.find(period => period.days === 30)!;
  if (month.currentObserved !== null && week.currentObserved !== null
    && (month.currentObserved < week.currentObserved
      || week.previousObserved !== null && month.currentObserved < week.currentObserved + week.previousObserved)) return invalid();
  const expectedState = selected.currentCoverage === "COMPLETE_FOR_QUERY" ? "READY"
    : selected.currentCoverage === "PARTIAL" ? "PARTIAL" : "NO_DATA";
  if (view.state !== expectedState) return invalid();
  const start = cutoff - days * DAY;
  let previousEnd = start, total = 0;
  for (const day of view.daily) {
    if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day.date) || !window(day.window)
      || !coveredCount(day.count, day.coverage) || typeof day.completeDay !== "boolean") return invalid();
    const midnight = Date.parse(day.date + "T00:00:00+09:00");
    if (!Number.isFinite(midnight) || new Date(midnight + KST).toISOString().slice(0, 10) !== day.date) return invalid();
    const from = Math.max(midnight, start), to = Math.min(midnight + DAY, cutoff);
    if (Date.parse(day.window.from) !== from || Date.parse(day.window.to) !== to || from !== previousEnd
      || day.completeDay !== (from === midnight && to === midnight + DAY)
      || selected.currentCoverage === "COMPLETE_FOR_QUERY" && day.coverage !== "COMPLETE_FOR_QUERY"
      || selected.currentCoverage === "UNAVAILABLE" && day.coverage !== "UNAVAILABLE") return invalid();
    previousEnd = to;
    total += day.count ?? 0;
  }
  if (!view.daily.length || previousEnd !== cutoff || !Number.isSafeInteger(total)
    || selected.currentObserved !== null && total !== selected.currentObserved) return invalid();
  return view;
}

export const reviewActivityApi = {
  async view(appId: number, days: 7 | 30, signal?: AbortSignal) {
    if (!Number.isSafeInteger(appId) || appId < 1 || appId > 4294967295 || ![7, 30].includes(days)) return invalid();
    const value = await serviceApi.request<unknown>(`/api/v1/review-activity/games/${appId}?days=${days}`, { signal });
    return validateReviewActivity(value, appId, days);
  },
};
