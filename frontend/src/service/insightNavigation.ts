export type InsightNavigationState = {
  returnTo?: string;
  searchContextId?: string;
  resultPosition?: number;
  marketProfile?: string;
  marketTagId?: number;
  marketRunId?: string;
  marketAppId?: number;
  reviewAppId?: number;
  reviewSnapshotId?: string;
};

const positiveId = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value > 0 && value <= 4294967295;
const runId = (value: unknown): value is string =>
  typeof value === "string" && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9223372036854775807n;
const uuid = (value: unknown): value is string =>
  typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value);

// Carry bounded route context only. Never retain nested router state or arbitrary return URLs.
export function navigationState(value: unknown): InsightNavigationState {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const input = value as Record<string, unknown>;
  const state: InsightNavigationState = {};
  if (typeof input.returnTo === "string" && input.returnTo.length <= 4096 &&
      /^\/(games|dashboard)(\?|$)/.test(input.returnTo) && !/[\\\u0000-\u001f\u007f]/.test(input.returnTo)) {
    state.returnTo = input.returnTo;
    if (uuid(input.searchContextId)) state.searchContextId = input.searchContextId;
    if (typeof input.resultPosition === "number" && Number.isSafeInteger(input.resultPosition) && input.resultPosition > 0 && input.resultPosition <= 1000000) state.resultPosition = input.resultPosition;
  }
  if (typeof input.marketProfile === "string" && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(input.marketProfile) &&
      positiveId(input.marketTagId) && runId(input.marketRunId) && positiveId(input.marketAppId)) {
    state.marketProfile = input.marketProfile;
    state.marketTagId = input.marketTagId;
    state.marketRunId = input.marketRunId;
    state.marketAppId = input.marketAppId;
  }
  if (positiveId(input.reviewAppId) && uuid(input.reviewSnapshotId)) {
    state.reviewAppId = input.reviewAppId;
    state.reviewSnapshotId = input.reviewSnapshotId;
  }
  return state;
}

export function listNavigationState(value: unknown): InsightNavigationState {
  const { returnTo, searchContextId, resultPosition } = navigationState(value);
  return {
    ...(returnTo ? { returnTo } : {}),
    ...(searchContextId ? { searchContextId } : {}),
    ...(resultPosition ? { resultPosition } : {}),
  };
}

export function marketNavigationState(value: unknown, market: { profile: string; tagId: number; runId: string }, appId: number): InsightNavigationState {
  return navigationState({ ...listNavigationState(value), marketProfile: market.profile, marketTagId: market.tagId, marketRunId: market.runId, marketAppId: appId });
}

export function marketReturnHref(value: unknown, appId: number | null): string | null {
  const state = navigationState(value);
  if (state.marketAppId !== appId || !state.marketProfile || !state.marketTagId || !state.marketRunId) return null;
  return "/market-insights?" + new URLSearchParams({ profile: state.marketProfile, tagId: String(state.marketTagId), runId: state.marketRunId, appId: String(appId) });
}

export function reviewNavigationState(value: unknown, appId: number, snapshotId?: string): InsightNavigationState {
  const state = navigationState(value);
  delete state.reviewAppId;
  delete state.reviewSnapshotId;
  if (positiveId(appId) && uuid(snapshotId)) {
    state.reviewAppId = appId;
    state.reviewSnapshotId = snapshotId;
  }
  return state;
}

export function reviewHref(appId: number, days: 7 | 30, value: unknown): string {
  const state = navigationState(value);
  const params = new URLSearchParams({ appId: String(appId), days: String(days) });
  if (state.reviewAppId === appId && state.reviewSnapshotId) params.set("snapshotId", state.reviewSnapshotId);
  return "/review-insights?" + params;
}
