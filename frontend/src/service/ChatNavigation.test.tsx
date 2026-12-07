import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { BrowserRouter, useLocation } from "react-router-dom";
import { SessionProvider } from "./SessionProvider";
import { ChatHistoryProvider } from "./ChatHistory";
import { ChatPreparation } from "./ChatPreparation";
import { ApiError, serviceApi } from "./api";

function CurrentPage() {
  const location = useLocation();
  return <><output aria-label="현재 경로">{location.pathname + location.search}</output>
    <output aria-label="복귀 상태">{JSON.stringify(location.state)}</output><ChatPreparation /></>;
}
beforeEach(() => {
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.spyOn(serviceApi, "me").mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  vi.spyOn(serviceApi, "chatAnswer");
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function open(path: string, state: unknown = null) {
  window.history.replaceState({ usr: state }, "", path);
  render(<BrowserRouter><SessionProvider><ChatHistoryProvider><CurrentPage /></ChatHistoryProvider></SessionProvider></BrowserRouter>);
  fireEvent.click(screen.getByRole("button", { name: "Youtopia 분석 도우미 열기" }));
  return within(screen.getByRole("dialog"));
}

it.each([
  ["/games/steam:570/steam", "7"],
  ["/games/steam:570/steam?days=invalid", "7"],
  ["/games/steam:570/steam?days=30", "30"],
  ["/games/steam:570/youtube?days=7", "7"],
  ["/games/steam:570?days=invalid", "30"],
])("uses the displayed period when opening review insights from %s", (path, days) => {
  const dialog = open(path, { returnTo: "/games?q=synthetic&page=2" });
  expect(dialog.getByText(`현재 화면: Steam 앱 570 · ${days}일`)).toBeVisible();
  const link = dialog.getByRole("link", { name: "게임별 리뷰 인사이트와 자료 기반 질문 열기" });
  expect(link).toHaveAttribute("href", `/review-insights?appId=570&days=${days}`);
  fireEvent.click(link);
  expect(screen.getByLabelText("복귀 상태")).toHaveTextContent('"returnTo":"/games?q=synthetic&page=2"');
  expect(serviceApi.chatAnswer).not.toHaveBeenCalled();
});

it("preserves the game and period to return after an inline administrator login", async () => {
  const path = "/games/steam:570/steam?days=7";
  const dialog = open(path, { returnTo: "/games?q=synthetic&page=2", unknown: "ignored" });
  fireEvent.click(await dialog.findByRole("link", { name: "관리자 로그인" }));
  expect(window.location.pathname).toBe("/admin/login");
  expect(screen.getByLabelText("복귀 상태")).toHaveTextContent(JSON.stringify({ from: path, loginReturnState: { returnTo: "/games?q=synthetic&page=2" } }));
  expect(serviceApi.chatAnswer).not.toHaveBeenCalled();
});

it.each([[570, true], [571, false]])("reuses a fixed market context only for its selected game %s", (appId, matches) => {
  const dialog = open(`/games/steam:${appId}/steam?days=7`, {
    marketProfile: "synthetic-7d", marketTagId: 701, marketRunId: "3", marketAppId: 570,
  });
  expect(dialog.getByRole("link", { name: "태그 시장 분석과 통계 기반 질문 열기" })).toHaveAttribute("href",
    matches ? "/market-insights?profile=synthetic-7d&tagId=701&runId=3&appId=570" : "/market-insights");
  expect(serviceApi.chatAnswer).not.toHaveBeenCalled();
});

it.each([[570, true], [571, false]])("keeps an archived review snapshot only for its game %s", (appId, matches) => {
  const snapshotId = "12345678-1234-4234-8234-123456789abc";
  const dialog = open(`/games/steam:${appId}/steam?days=7`, { reviewAppId: 570, reviewSnapshotId: snapshotId });
  expect(dialog.getByRole("link", { name: "게임별 리뷰 인사이트와 자료 기반 질문 열기" })).toHaveAttribute("href",
    `/review-insights?appId=${appId}&days=7` + (matches ? `&snapshotId=${snapshotId}` : ""));
  expect(serviceApi.chatAnswer).not.toHaveBeenCalled();
});

it.each(["steam:0", "steam:9999999999", "not-a-game"])("does not turn invalid game %s into a review request link", gameId => {
  const dialog = open(`/games/${gameId}/steam`);
  expect(dialog.getByRole("link", { name: "게임별 리뷰 인사이트와 자료 기반 질문 열기" })).toHaveAttribute("href", "/review-insights");
  expect(serviceApi.chatAnswer).not.toHaveBeenCalled();
});
