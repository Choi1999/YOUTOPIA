import { ApiError, serviceApi } from "./api";

export type MarketScope = { profile: string; tagId: number; tagName: string; sourceLanguage: string; runId: string; windowDays: number; asOf: string; state: string };
export type MarketCatalog = { state: string; scopes: MarketScope[]; message: string };
export type MarketWindow = { from: string; to: string; previousFrom: string | null };
export type MarketCoverage = { targetGames: number; eligibleGames: number; excludedGames: number; expectedSlots: number; completeSlots: number; completeSlotCoverage: string; pairedSlots: number; pairedSlotCoverage: string };
export type MarketMetric = { id: string; label: string; value: string | null; unit: string; denominator: string | null; state: "AVAILABLE" | "UNAVAILABLE"; reason: string | null };
export type MarketBenchmark = { appId: number; gameName: string; alignedSlots: number; pairedSlots: number; metrics: MarketMetric[] };
export type MarketView = { state: string; profile: string; tagId: number; tagName: string; runId: string; windowDays: number; slotSeconds: number; window: MarketWindow; asOf: string; membershipCapturedAt: string; population: string; calculationVersion: string; minGameCoverage: string; minCompleteSlotCoverage: string; coverage: MarketCoverage; comparisonState: string; metrics: MarketMetric[]; benchmarks: MarketBenchmark[]; selectedAppId: number | null; selectedGame: MarketBenchmark | null; limitations: string[]; contextDigest: string };
export type MarketSelection = { profile: string; tagId: number; runId?: string; appId?: number };
export type MarketQuestion = "SUMMARY" | "GROWTH" | "CONCENTRATION" | "BENCHMARK" | "CUSTOM";
export type MarketChatStatus = { available: boolean; state: string; message: string; questions: { id: Exclude<MarketQuestion, "CUSTOM">; text: string }[]; accessPolicy: string; maxCustomTextLength: number };
export type MarketContextRequest = { profile: string; tagId: number; runId: string; appId?: number; contextDigest: string; questionId: MarketQuestion; text?: string };
export type MarketPrepared = { profile: string; tagId: number; runId: string; appId: number | null; contextDigest: string; answerContextDigest: string; questionId: MarketQuestion; questionText: string; answerable: boolean; reason: string; metrics: MarketMetric[]; coverage: MarketCoverage; window: MarketWindow; limitations: string[] };
export type MarketRequest = MarketContextRequest & { requestId: string; answerContextDigest: string };
export type MarketPoint = { text: string; metricIds: string[] };
export type MarketAnswer = { requestId: string; questionId: MarketQuestion; replayed: boolean; basis: string; profile: string; tagId: number; runId: string; appId: number | null; contextDigest: string; answerContextDigest: string; questionText: string; summary: string; observations: MarketPoint[]; interpretations: MarketPoint[]; causeCandidates: MarketPoint[]; recommendations: MarketPoint[]; metrics: MarketMetric[]; coverage: MarketCoverage; window: MarketWindow; limitations: string[] };

const profile = (v: unknown): v is string => typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(v);
const text = (v: unknown, max = 4000): v is string => typeof v === "string" && Array.from(v).length <= max;
const nonempty = (v: unknown, max = 4000): v is string => text(v, max) && Boolean(v.trim());
const integer = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const app = (v: unknown): v is number => integer(v) && v > 0 && v <= 4294967295;
const hash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const date = (v: unknown): v is string => typeof v === "string" && Number.isFinite(Date.parse(v));
export const marketRun = (v: unknown): v is string => typeof v === "string" && /^[1-9][0-9]{0,18}$/.test(v) && BigInt(v) <= 9223372036854775807n;
export const marketDecimal = (v: unknown): v is string => typeof v === "string" && v.length <= 128 && /^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(v);
const ratio = (v: unknown): v is string => marketDecimal(v) && Number(v) >= 0 && Number(v) <= 1;
const strings = (v: unknown, limit = 32): v is string[] => Array.isArray(v) && v.length <= limit && v.every(x => text(x));
const questions = new Set(["SUMMARY", "GROWTH", "CONCENTRATION", "BENCHMARK", "CUSTOM"]);
const viewStates = new Set(["READY", "NO_ELIGIBLE_GAMES", "INSUFFICIENT_COMPLETE_SLOTS"]);
const catalogStates = new Set(["AVAILABLE", "EMPTY", "NOT_CONFIGURED", "PENDING_CONTRACT", "PERMISSION_UNCONFIRMED", "SOURCE_UNAVAILABLE"]);
const comparisonStates = new Set(["NOT_REQUESTED", "NO_ELIGIBLE_GAMES", "INSUFFICIENT_PAIRED_SLOTS", "ZERO_BASELINE", "READY"]);
function invalid(): never { throw new ApiError(0, "INVALID_RESPONSE"); }
function uniqueMetrics(v: MarketMetric[]) { return new Set(v.map(m => m.id)).size === v.length; }
const sameFields = (a: object, b: object, fields: string[]) => fields.every(key => (a as Record<string, unknown>)[key] === (b as Record<string, unknown>)[key]);
const sameMetric = (a: MarketMetric, b: MarketMetric) => sameFields(a, b, ["id", "label", "value", "unit", "denominator", "state", "reason"]);
const coverageFields = ["targetGames", "eligibleGames", "excludedGames", "expectedSlots", "completeSlots", "completeSlotCoverage", "pairedSlots", "pairedSlotCoverage"];
const sameCoverage = (a: MarketCoverage, b: MarketCoverage) => sameFields(a, b, coverageFields);
const sameWindow = (a: MarketWindow, b: MarketWindow) => sameFields(a, b, ["from", "to", "previousFrom"]);
function validMetric(v: MarketMetric) {
  if (!v || !nonempty(v.id, 160) || !nonempty(v.label, 300) || !text(v.unit, 40) || !(v.denominator === null || marketDecimal(v.denominator) && !v.denominator.startsWith("-")) || !(v.reason === null || text(v.reason, 300))) return false;
  if (v.state === "UNAVAILABLE") return v.value === null;
  if (v.state !== "AVAILABLE" || !marketDecimal(v.value)) return false;
  if (v.value.startsWith("-") && !v.id.endsWith("changePercent") && !v.id.endsWith("changeAbsolute")) return false;
  if ((v.id.endsWith("Percent") || v.id.endsWith("Percentile")) && !v.id.endsWith("changePercent") && (Number(v.value) < 0 || Number(v.value) > 100)) return false;
  return true;
}
function validMetrics(v: MarketMetric[]) { return Array.isArray(v) && v.length <= 64 && v.every(validMetric) && uniqueMetrics(v); }
function validCoverage(v: MarketCoverage) {
  return v && [v.targetGames, v.eligibleGames, v.excludedGames, v.expectedSlots, v.completeSlots, v.pairedSlots].every(integer)
    && v.targetGames === v.eligibleGames + v.excludedGames && v.expectedSlots > 0 && v.completeSlots <= v.expectedSlots && v.pairedSlots <= v.completeSlots
    && ratio(v.completeSlotCoverage) && ratio(v.pairedSlotCoverage)
    && Math.abs(Number(v.completeSlotCoverage) - v.completeSlots / v.expectedSlots) < 1e-10
    && Math.abs(Number(v.pairedSlotCoverage) - v.pairedSlots / v.expectedSlots) < 1e-10;
}
function validWindow(v: MarketWindow) { return v && date(v.from) && date(v.to) && Date.parse(v.from) < Date.parse(v.to) && (v.previousFrom === null || date(v.previousFrom) && Date.parse(v.previousFrom) < Date.parse(v.from)); }
function validBenchmark(v: MarketBenchmark) { return v && app(v.appId) && nonempty(v.gameName, 512) && integer(v.alignedSlots) && integer(v.pairedSlots) && validMetrics(v.metrics); }
function sameBenchmark(a: MarketBenchmark, b: MarketBenchmark) { return sameFields(a, b, ["appId", "gameName", "alignedSlots", "pairedSlots"]) && sameMetrics(a.metrics, b.metrics); }
function sameMetrics(a: MarketMetric[], b: MarketMetric[]) { return a.length === b.length && a.every(m => b.some(other => sameMetric(m, other))); }

/** Format the decimal text without converting large values or signed fractions to Number. */
export function marketNumber(value: string | null | undefined) {
  if (value === null || value === undefined || !marketDecimal(value)) return "미제공";
  const negative = value.startsWith("-");
  const [whole, fraction = ""] = (negative ? value.slice(1) : value).split(".");
  const trimmed = fraction.replace(/0+$/, "");
  const sign = negative && (whole !== "0" || trimmed.length > 0) ? "−" : "";
  return sign + whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (trimmed ? "." + trimmed : "");
}
export function marketRatioPercent(value: string) {
  if (!ratio(value)) return "미제공";
  const [whole, fraction = ""] = value.split(".");
  const padded = fraction.padEnd(2, "0");
  const integerPart = (whole + padded.slice(0, 2)).replace(/^0+(?=\d)/, "");
  return marketNumber(integerPart + (padded.length > 2 ? "." + padded.slice(2) : "")) + "%";
}
export function validateMarketCatalog(v: MarketCatalog) {
  if (!v || !catalogStates.has(v.state) || !text(v.message) || !Array.isArray(v.scopes) || v.scopes.length > 1000 || (v.state !== "AVAILABLE" && v.scopes.length > 0)) return invalid();
  if (!v.scopes.every(s => s && profile(s.profile) && app(s.tagId) && nonempty(s.tagName, 512) && nonempty(s.sourceLanguage, 32) && marketRun(s.runId) && [1, 3, 7].includes(s.windowDays) && date(s.asOf) && viewStates.has(s.state)) || new Set(v.scopes.map(s => s.profile + ":" + s.tagId)).size !== v.scopes.length) return invalid();
  return v;
}
export function validateMarketView(v: MarketView, requested: MarketSelection) {
  if (!v || v.profile !== requested.profile || v.tagId !== requested.tagId || (requested.runId && v.runId !== requested.runId) || v.selectedAppId !== (requested.appId ?? null)
    || !profile(v.profile) || !app(v.tagId) || !nonempty(v.tagName, 512) || !marketRun(v.runId) || !viewStates.has(v.state)
    || ![1, 3, 7].includes(v.windowDays) || !integer(v.slotSeconds) || v.slotSeconds < 60 || v.slotSeconds > 86400 || 86400 % v.slotSeconds !== 0
    || !validWindow(v.window) || !date(v.asOf) || !date(v.membershipCapturedAt) || Date.parse(v.window.to) > Date.parse(v.asOf)
    || Date.parse(v.window.to) - Date.parse(v.window.from) !== v.windowDays * 86400000
    || v.population !== "CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM" || v.calculationVersion !== "tag-ccu-exact-slots-v1"
    || !ratio(v.minGameCoverage) || Number(v.minGameCoverage) <= 0 || !ratio(v.minCompleteSlotCoverage) || Number(v.minCompleteSlotCoverage) <= 0
    || !validCoverage(v.coverage) || !comparisonStates.has(v.comparisonState) || !validMetrics(v.metrics) || !strings(v.limitations) || !hash(v.contextDigest)
    || !Array.isArray(v.benchmarks) || v.benchmarks.length > 1000 || !v.benchmarks.every(validBenchmark) || new Set(v.benchmarks.map(b => b.appId)).size !== v.benchmarks.length || v.benchmarks.length !== v.coverage.eligibleGames) return invalid();
  if (v.coverage.expectedSlots !== v.windowDays * 86400 / v.slotSeconds || v.benchmarks.some(b => b.alignedSlots > v.coverage.completeSlots || b.pairedSlots > v.coverage.pairedSlots)) return invalid();
  if (v.state === "READY" && (v.coverage.eligibleGames < 1 || Number(v.coverage.completeSlotCoverage) < Number(v.minCompleteSlotCoverage)) || v.state === "NO_ELIGIBLE_GAMES" && v.coverage.eligibleGames !== 0) return invalid();
  if (v.selectedAppId === null ? v.selectedGame !== null : !v.selectedGame || !v.benchmarks.some(b => sameBenchmark(b, v.selectedGame!))) return invalid();
  return v;
}
export function validateMarketStatus(v: MarketChatStatus) {
  if (!v || typeof v.available !== "boolean" || !nonempty(v.state, 100) || !text(v.message) || v.accessPolicy !== "ADMIN_MARKET_INSIGHTS" || v.maxCustomTextLength !== 400 || !Array.isArray(v.questions) || v.questions.length > 4 || !v.questions.every(q => q && questions.has(q.id) && q.id !== ("CUSTOM" as string) && nonempty(q.text, 400)) || new Set(v.questions.map(q => q.id)).size !== v.questions.length) return invalid();
  return v;
}
export function validateMarketPrepared(v: MarketPrepared, requested: MarketContextRequest, view: MarketView) {
  const expected = [...view.metrics, ...(view.selectedGame?.metrics ?? []).map(m => ({ ...m, id: "selected." + m.id, label: "선택 게임 · " + m.label }))];
  if (!v || !sameFields(v, requested, ["profile", "tagId", "runId", "contextDigest", "questionId"]) || v.appId !== (requested.appId ?? null)
    || v.profile !== view.profile || v.tagId !== view.tagId || v.runId !== view.runId || v.contextDigest !== view.contextDigest || v.appId !== view.selectedAppId
    || !hash(v.answerContextDigest) || !nonempty(v.questionText, 400) || requested.questionId === "CUSTOM" && v.questionText !== requested.text
    || typeof v.answerable !== "boolean" || !nonempty(v.reason, 200) || !validMetrics(v.metrics) || !sameMetrics(v.metrics, expected)
    || !validCoverage(v.coverage) || !sameCoverage(v.coverage, view.coverage) || !validWindow(v.window) || !sameWindow(v.window, view.window) || !strings(v.limitations)
    || v.answerable && !v.metrics.some(m => m.state === "AVAILABLE")) return invalid();
  return v;
}
export function validateMarketAnswer(v: MarketAnswer, request: MarketRequest, prepared: MarketPrepared) {
  if (!v || !sameFields(v, request, ["requestId", "profile", "tagId", "runId", "contextDigest", "answerContextDigest", "questionId"]) || v.appId !== (request.appId ?? null)
    || !sameFields(v, prepared, ["profile", "tagId", "runId", "contextDigest", "answerContextDigest", "questionId", "questionText", "appId"])
    || v.basis !== "TAG_MARKET_EDA_RUN" || typeof v.replayed !== "boolean" || !nonempty(v.summary, 6000) || !validMetrics(v.metrics) || !sameMetrics(v.metrics, prepared.metrics)
    || !validCoverage(v.coverage) || !sameCoverage(v.coverage, prepared.coverage) || !validWindow(v.window) || !sameWindow(v.window, prepared.window) || !strings(v.limitations)) return invalid();
  const ids = new Set(prepared.metrics.filter(m => m.state === "AVAILABLE").map(m => m.id));
  for (const points of [v.observations, v.interpretations, v.causeCandidates, v.recommendations]) if (!Array.isArray(points) || points.length > 3 || !points.every(p => p && nonempty(p.text, 2000) && strings(p.metricIds, 6) && p.metricIds.length > 0 && new Set(p.metricIds).size === p.metricIds.length && p.metricIds.every(id => ids.has(id)))) return invalid();
  if (!v.observations.length) return invalid();
  return v;
}
export const marketInsightsApi = {
  async scopes(signal?: AbortSignal) { return validateMarketCatalog(await serviceApi.request<MarketCatalog>("/api/v1/market-insights/scopes", { signal })); },
  async view(selection: MarketSelection, signal?: AbortSignal) {
    const p = new URLSearchParams({ profile: selection.profile, tagId: String(selection.tagId), ...(selection.runId ? { runId: selection.runId } : {}), ...(selection.appId ? { appId: String(selection.appId) } : {}) });
    return validateMarketView(await serviceApi.request<MarketView>("/api/v1/market-insights?" + p, { signal }), selection);
  },
  async status(signal?: AbortSignal) { return validateMarketStatus(await serviceApi.request<MarketChatStatus>("/api/v1/market-insights/chat/status", { signal })); },
  async context(request: MarketContextRequest, view: MarketView, account: string, signal?: AbortSignal) {
    return validateMarketPrepared(await serviceApi.request<MarketPrepared>("/api/v1/market-insights/chat/context", { method: "POST", body: request, account, signal }), request, view);
  },
  async answer(request: MarketRequest, prepared: MarketPrepared, account: string, signal?: AbortSignal) {
    return validateMarketAnswer(await serviceApi.request<MarketAnswer>("/api/v1/market-insights/chat/answers", { method: "POST", body: request, account, signal, timeoutMs: 35000 }), request, prepared);
  },
};
