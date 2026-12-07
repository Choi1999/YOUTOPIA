import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ServiceApp } from "./ServiceApp";
import { ApiError, serviceApi, type Detail, type Publications } from "./api";

const stamp = "2026-12-07T10:00:00Z";
const detail: Detail = {
  game: { gameId: "steam:570", steamAppId: 570, name: "Synthetic Linked Game",
    developers: { availability: "EMPTY", value: [] }, releaseAt: { availability: "UNAVAILABLE", value: null },
    steamConnection: "CONNECTED", youtubeConnection: "PENDING_CONTRACT",
    currentCcu: { availability: "UNAVAILABLE", value: null, observedAt: null },
    peak24h: { availability: "UNAVAILABLE", value: null, observedAt: null },
    newYoutubeVideos: { availability: "UNAVAILABLE", value: null, observedAt: null }, freshness: "UNASSESSED" },
  asOf: stamp, youtubePreviewAvailability: "PENDING_CONTRACT",
  steamPreview: { appId: 570, days: 30, dataStatus: "EMPTY", freshnessStatus: "UNASSESSED", lastObservedAt: null, points: [] },
};

function publications(params: URLSearchParams): Publications {
  return { appId: 570, days: Number(params.get("days")), asOf: stamp, timezone: "Asia/Seoul",
    dataStatus: "AVAILABLE", coverage: "UNASSESSED", missingPublishedAt: 0,
    selectedDate: "2026-12-07", videoScope: "date", points: [],
    videos: { content: [{ videoId: "abcdefghijk", title: "Synthetic saved video", publishedAt: stamp, firstObservedAt: stamp }],
      page: { number: 0, size: 20, totalElements: 1, hasNext: false } } };
}

function go(path: string, state: unknown = null) {
  window.history.replaceState({ key: crypto.randomUUID(), usr: state }, "", path);
  return render(<ServiceApp />);
}

beforeEach(() => {
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.spyOn(serviceApi, "me").mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  vi.spyOn(serviceApi, "detail").mockResolvedValue(detail);
  vi.spyOn(serviceApi, "ccu").mockResolvedValue({ ...detail.steamPreview, days: 7 });
  vi.spyOn(serviceApi, "publications").mockImplementation(async (_id, params) => publications(params));
  vi.spyOn(serviceApi, "games").mockResolvedValue({ content: [detail.game], asOf: stamp,
    page: { number: 0, size: 20, totalElements: 1, totalPages: 1 }, dataStatus: "AVAILABLE", freshness: "UNASSESSED" });
  vi.spyOn(serviceApi, "classifications").mockResolvedValue({ state: "EMPTY", options: [], meaning: "합성" });
  vi.spyOn(serviceApi, "steamTags").mockResolvedValue({ state: "EMPTY", options: [], meaning: "합성" });
  vi.spyOn(serviceApi, "video").mockRejectedValue(new ApiError(503, "SYNTHETIC_UNAVAILABLE"));
  vi.spyOn(serviceApi, "request").mockRejectedValue(new ApiError(503, "SYNTHETIC_UNAVAILABLE"));
});

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it("keeps sibling navigation and the original filtered list when CCU is unavailable", async () => {
  vi.mocked(serviceApi.ccu).mockRejectedValue(new ApiError(503, "SYNTHETIC_CCU_UNAVAILABLE"));
  const returnTo = "/games?q=Synthetic&days=7&page=2&sort=name&tagId=701";
  go("/games/steam:570/steam?days=7", { returnTo });
  await screen.findAllByRole("alert");
  fireEvent.click(screen.getByRole("link", { name: "YouTube 관측 →" }));
  expect(await screen.findByLabelText("게시 영상 기간")).toHaveValue("7");
  expect(serviceApi.publications).toHaveBeenCalledWith("steam:570", expect.any(URLSearchParams), expect.any(AbortSignal));
  fireEvent.click(screen.getByRole("link", { name: "← 게임 상세" }));
  await screen.findByRole("heading", { name: detail.game.name });
  fireEvent.click(screen.getByRole("link", { name: "← 게임 목록" }));
  await waitFor(() => expect(window.location.pathname + window.location.search).toBe(returnTo));
});

it("opens the correction tool for invalid native-video direct URLs without requesting statistics", async () => {
  go("/charts/youtube?videoId=invalid&days=30");
  expect(await screen.findByRole("alert")).toHaveTextContent("URL의 영상 ID");
  expect(screen.getByLabelText("YouTube 영상 ID").closest("details")).toHaveAttribute("open");
  expect(screen.getByLabelText("관측 기간")).toHaveValue("30");
  expect(serviceApi.video).not.toHaveBeenCalled();
});

it.each([{ appId: 730 }, { days: 30 }, { videoScope: "period" as const }])(
  "does not expose stale publication targets for response mismatch %j", async changes => {
    vi.mocked(serviceApi.publications).mockImplementation(async (_id, params) => ({ ...publications(params), ...changes }));
    go("/games/steam:570/youtube?days=7");
    expect(await screen.findByRole("alert")).toHaveTextContent("서버 응답을 확인할 수 없습니다");
    expect(screen.queryByRole("link", { name: "Synthetic saved video" })).toBeNull();
    expect(screen.queryByRole("link", { name: "저장된 영상 통계 보기" })).toBeNull();
    expect(screen.queryByText(/선택 날짜에 관측한 게시 영상 없음/)).toBeNull();
  },
);

it.each([
  ["/games/steam:570?days=7", "리뷰 인사이트 →", "7"],
  ["/games/steam:570?days=7", "이 게임의 리뷰 인사이트 보기", "7"],
  ["/games/steam:570/steam?days=30", "Steam 리뷰 인사이트 보기", "30"],
])("keeps flat list-return context from %s via %s", async (path, label, days) => {
  const state = { returnTo: "/games?q=Synthetic&page=2&days=7&tagId=701", searchContextId: "12345678-1234-4234-8234-123456789abc", resultPosition: 42 };
  go(path, state);
  fireEvent.click(await screen.findByRole("link", { name: label }));
  await waitFor(() => expect(window.location.pathname).toBe("/review-insights"));
  expect(new URLSearchParams(window.location.search).get("appId")).toBe("570");
  expect(new URLSearchParams(window.location.search).get("days")).toBe(days);
  expect(window.history.state.usr).toMatchObject(state);
});

it.each([
  ["/games/steam:570?days=7", "리뷰 인사이트 →"],
  ["/games/steam:570?days=7", "이 게임의 리뷰 인사이트 보기"],
  ["/games/steam:570/steam?days=7", "Steam 리뷰 인사이트 보기"],
])("retains only the same game's archived snapshot through %s via %s", async (path, label) => {
  const snapshot = "12345678-1234-4234-8234-123456789abc";
  const view = go(path, { reviewAppId: 570, reviewSnapshotId: snapshot });
  expect(await screen.findByRole("link", { name: label })).toHaveAttribute("href",
    "/review-insights?appId=570&days=7&snapshotId=" + snapshot);
  view.unmount();
  go(path, { reviewAppId: 730, reviewSnapshotId: snapshot });
  expect(await screen.findByRole("link", { name: label })).toHaveAttribute("href",
    "/review-insights?appId=570&days=7");
});
