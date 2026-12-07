import { ApiError, serviceApi } from "./api";

export type GameNewsEvent = {
  id: string;
  title: string;
  url: string;
  publishedAt: string;
  summary: string;
  sourceFeed: "steam_community_announcements";
};
export type GameNewsMethod = {
  name: "STEAM_GET_NEWS_FOR_APP";
  feed: "steam_community_announcements";
  requestedCount: number;
  maxPages: number;
  pagesFetched: number;
  returnedItems: number;
  acceptedItems: number;
  discardedItems: number;
  stopReason: "EMPTY_RESPONSE" | "WINDOW_BOUNDARY" | "SHORT_PAGE" | "PAGE_LIMIT" | "REQUEST_FAILED" | "NON_ADVANCING_CURSOR";
};
export type GameNewsView = {
  state: "READY" | "PARTIAL" | "NO_EVENTS_IN_SAMPLE" | "NOT_CONFIGURED" | "NO_SNAPSHOT";
  appId: number;
  gameId: string;
  days: 7 | 30;
  asOf: string | null;
  window: { from: string; to: string } | null;
  sourceCoverage: "BOUNDED_FEED_SAMPLE" | null;
  events: GameNewsEvent[] | null;
  method: GameNewsMethod | null;
  limitations: string[];
  message: string;
};

const DAY_NS = 86400n * 1_000_000_000n;
const UINT64_MAX = 18446744073709551615n;
const FEED = "steam_community_announcements";
const stops = new Set(["EMPTY_RESPONSE", "WINDOW_BOUNDARY", "SHORT_PAGE", "PAGE_LIMIT", "REQUEST_FAILED", "NON_ADVANCING_CURSOR"]);
const partialStops = new Set(["REQUEST_FAILED", "NON_ADVANCING_CURSOR"]);
const missingStates = new Set(["NOT_CONFIGURED", "NO_SNAPSHOT"]);
const invalid = (): never => { throw new ApiError(0, "INVALID_RESPONSE"); };
const integer = (value: unknown, min: number, max: number): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
const text = (value: unknown, max: number, empty = false): value is string => typeof value === "string"
  && value.length <= max * 2 && Array.from(value).length <= max && (empty || value.trim().length > 0);
const identifier = (value: unknown): value is string => typeof value === "string"
  && value.length >= 1 && value.length <= 20 && !/[^0-9]/.test(value) && BigInt(value) <= UINT64_MAX;

function instant(value: unknown): bigint | null {
  if (typeof value !== "string") return null;
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z$/.exec(value);
  if (!match || match[0] !== value) return null;
  const milliseconds = Date.parse(match[1] + "Z");
  if (!Number.isFinite(milliseconds) || new Date(milliseconds).toISOString().slice(0, 19) !== match[1]) return null;
  return BigInt(milliseconds) * 1_000_000n + BigInt((match[2] ?? "").padEnd(9, "0"));
}

/** Only the three verified Steam announcement URL forms can create an active link. */
export function isSafeGameNewsUrl(value: unknown, appId: number): value is string {
  if (typeof value !== "string" || value.length > 500) return false;
  const match = /^https:\/\/(store\.steampowered\.com|steamcommunity\.com|steamstore-a\.akamaihd\.net)(\/[^?#]*)$/.exec(value);
  if (!match || match[0] !== value) return false;
  const prefix = match[1] === "store.steampowered.com" ? `/news/app/${appId}/view/`
    : match[1] === "steamcommunity.com" ? `/games/${appId}/announcements/detail/`
      : "/news/externalpost/steam_community_announcements/";
  if (!match[2].startsWith(prefix)) return false;
  const suffix = match[2].slice(prefix.length);
  return identifier(suffix.endsWith("/") ? suffix.slice(0, -1) : suffix);
}

/** Bind cached announcements to the requested game and publication window before display. */
export function validateGameNews(value: unknown, appId: number, days: 7 | 30): GameNewsView {
  if (!value || typeof value !== "object") return invalid();
  const view = value as GameNewsView;
  if (view.appId !== appId || view.gameId !== `steam:${appId}` || view.days !== days
    || !text(view.message, 1000) || !Array.isArray(view.limitations) || view.limitations.length > 32
    || !view.limitations.every(item => text(item, 4000))) return invalid();
  if (missingStates.has(view.state)) {
    if (view.asOf !== null || view.window !== null || view.sourceCoverage !== null
      || view.events !== null || view.method !== null) return invalid();
    return view;
  }
  if (!["READY", "PARTIAL", "NO_EVENTS_IN_SAMPLE"].includes(view.state)
    || view.sourceCoverage !== "BOUNDED_FEED_SAMPLE" || !view.window
    || !Array.isArray(view.events) || view.events.length > 300 || !view.method) return invalid();
  const asOf = instant(view.asOf), from = instant(view.window.from), to = instant(view.window.to);
  if (asOf === null || from === null || to === null || to !== asOf || from !== to - BigInt(days) * DAY_NS) return invalid();
  const method = view.method;
  if (method.name !== "STEAM_GET_NEWS_FOR_APP" || method.feed !== FEED
    || !integer(method.requestedCount, 1, 100) || !integer(method.maxPages, 1, 3)
    || !integer(method.pagesFetched, 1, method.maxPages)
    || !integer(method.returnedItems, 0, method.requestedCount * method.pagesFetched)
    || !integer(method.acceptedItems, view.events.length, method.returnedItems)
    || !integer(method.discardedItems, 0, method.returnedItems)
    || method.acceptedItems + method.discardedItems !== method.returnedItems || !stops.has(method.stopReason)) return invalid();
  const expected = partialStops.has(method.stopReason) ? "PARTIAL" : view.events.length ? "READY" : "NO_EVENTS_IN_SAMPLE";
  if (view.state !== expected) return invalid();
  const ids = new Set<string>();
  for (const event of view.events) {
    if (!event || !identifier(event.id) || ids.has(event.id) || !text(event.title, 300)
      || !text(event.summary, 800, true) || event.sourceFeed !== FEED || !isSafeGameNewsUrl(event.url, appId)) return invalid();
    const published = instant(event.publishedAt);
    if (published === null || published < from || published >= to) return invalid();
    ids.add(event.id);
  }
  return view;
}

export async function loadGameNews(appId: number, days: 7 | 30, signal?: AbortSignal) {
  if (!integer(appId, 1, 4294967295) || ![7, 30].includes(days)) return invalid();
  const gameId = encodeURIComponent(`steam:${appId}`);
  const value = await serviceApi.request<unknown>(`/api/v1/games/${gameId}/events?days=${days}`, { signal });
  return validateGameNews(value, appId, days);
}
export const gameNewsApi = { view: loadGameNews };
