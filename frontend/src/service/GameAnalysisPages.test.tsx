import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, useNavigationType } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, serviceApi, type Detail } from "./api";
import { GameAnalysisPage } from "./GameAnalysisPages";
import { ServiceSessionContext } from "./SessionProvider";
import { ThemeProvider } from "../theme/ThemeProvider";

vi.mock("./GameKeywordsPage", () => ({ GameKeywordsPanel: (props: {
  appId: number; days: number; snapshotId?: string; term?: string | null;
  onTermChange: (term: string | null, snapshotId?: string) => void;
}) => <section aria-label="연결된 어절 패널"><output aria-label="어절 패널 범위">{JSON.stringify(props)}</output>
  <button onClick={() => props.onTermChange("음악", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")}>합성 어절 선택</button>
</section> }));
vi.mock("./GameNewsPage", () => ({ GameNewsPanel: (props: { appId: number; days: number }) =>
  <section aria-label="연결된 공식 공지 패널">{JSON.stringify(props)}</section> }));

const pin = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const nextPin = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const session = { status: "guest" as const, identity: null, generation: 1,
  refresh: async () => {}, login: async () => {}, logout: async () => {} };
const detail = { game: { gameId: "steam:570", steamAppId: 570, name: "합성 선택 게임" } } as Detail;

function RouteProbe() {
  const location = useLocation(), navigate = useNavigate(), action = useNavigationType();
  return <><output aria-label="현재 검사 경로">{location.pathname + location.search}</output>
    <output aria-label="현재 검사 문맥">{JSON.stringify(location.state)}</output>
    <output aria-label="검사 이동 방식">{action}</output>
    <button onClick={() => navigate(-1)}>검사 이전</button><button onClick={() => navigate(1)}>검사 다음</button></>;
}
function open(path: string, state: unknown = null) {
  return render(<ServiceSessionContext.Provider value={session}>
    <MemoryRouter initialEntries={["/games", { pathname: path.split("?")[0], search: path.includes("?") ? "?" + path.split("?")[1] : "", state }]} initialIndex={1}>
      <ThemeProvider><RouteProbe /><Routes>
        <Route path="/games" element={<h1>검사용 게임 목록</h1>} />
        <Route path="/games/:gameId/reactions" element={<GameAnalysisPage kind="reactions" />} />
        <Route path="/games/:gameId/keywords" element={<GameAnalysisPage kind="keywords" />} />
        <Route path="/games/:gameId/events" element={<GameAnalysisPage kind="events" />} />
        <Route path="/review-insights" element={<h1>정식 리뷰 인사이트 화면</h1>} />
      </Routes></ThemeProvider>
    </MemoryRouter>
  </ServiceSessionContext.Provider>);
}
const route = () => screen.getByLabelText("현재 검사 경로").textContent!;
const state = () => JSON.parse(screen.getByLabelText("현재 검사 문맥").textContent!);
const keyword = () => JSON.parse(screen.getByLabelText("어절 패널 범위").textContent!);
beforeEach(() => {
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "detail").mockResolvedValue(detail);
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllEnvs(); });

it("replaces a historical reaction route with canonical review scope and sanitized navigation", async () => {
  open(`/games/steam:570/reactions?days=7&snapshotId=${pin}`, { returnTo: "/games?q=합성", arbitrary: "drop-this" });
  await screen.findByRole("heading", { name: "정식 리뷰 인사이트 화면" });
  expect(route()).toBe(`/review-insights?appId=570&days=7&snapshotId=${pin}`);
  expect(state()).toEqual({ returnTo: "/games?q=합성" });
  expect(screen.getByLabelText("검사 이동 방식")).toHaveTextContent("REPLACE");
  expect(serviceApi.detail).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "검사 이전" }));
  expect(await screen.findByRole("heading", { name: "검사용 게임 목록" })).toBeVisible();
});

it("preserves invalid explicit reaction query values for the canonical screen to reject", async () => {
  open("/games/steam:570/reactions?days=invalid&snapshotId=broken", { reviewAppId: 570, reviewSnapshotId: pin });
  await screen.findByRole("heading", { name: "정식 리뷰 인사이트 화면" });
  expect(route()).toBe("/review-insights?appId=570&days=invalid&snapshotId=broken");
  expect(serviceApi.detail).not.toHaveBeenCalled();
});

it("carries a same-game stored review pin while ignoring another game's pin", async () => {
  const first = open("/games/steam:570/keywords?days=7", { reviewAppId: 570, reviewSnapshotId: pin });
  expect(await screen.findByLabelText("연결된 어절 패널")).toBeVisible();
  expect(keyword()).toMatchObject({ appId: 570, days: 7, snapshotId: pin, term: null });
  first.unmount();
  open("/games/steam:570/keywords?days=7", { reviewAppId: 620, reviewSnapshotId: pin });
  expect(await screen.findByLabelText("연결된 어절 패널")).toBeVisible();
  expect(keyword().snapshotId).toBeUndefined();
});

it("gives a URL snapshot precedence and pins the verified snapshot when an exact term is selected", async () => {
  open(`/games/steam:570/keywords?days=7&snapshotId=${nextPin}&keywordTerm=조작`,
    { returnTo: "/games?q=합성", reviewAppId: 570, reviewSnapshotId: pin, arbitrary: "drop-this" });
  await screen.findByLabelText("연결된 어절 패널");
  expect(keyword()).toMatchObject({ snapshotId: nextPin, term: "조작" });
  fireEvent.click(screen.getByRole("button", { name: "합성 어절 선택" }));
  expect(new URLSearchParams(route().split("?")[1]).get("keywordTerm")).toBe("음악");
  expect(new URLSearchParams(route().split("?")[1]).get("snapshotId")).toBe(nextPin);
  expect(state()).toEqual({ returnTo: "/games?q=합성", reviewAppId: 570, reviewSnapshotId: nextPin });
  fireEvent.click(screen.getByRole("button", { name: "검사 이전" }));
  await waitFor(() => expect(keyword().term).toBe("조작"));
  fireEvent.click(screen.getByRole("button", { name: "검사 다음" }));
  await waitFor(() => expect(keyword().term).toBe("음악"));
});

it("makes invalid pins explicit and clears both URL and inherited state before requesting latest data", async () => {
  open("/games/steam:570/keywords?days=7&snapshotId=broken", { reviewAppId: 570, reviewSnapshotId: pin });
  expect(screen.getByRole("alert")).toHaveTextContent("분석 묶음 주소");
  expect(screen.queryByLabelText("연결된 어절 패널")).toBeNull();
  expect(serviceApi.detail).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "최신 분석 자료 보기" }));
  await screen.findByLabelText("연결된 어절 패널");
  expect(keyword().snapshotId).toBeUndefined();
  expect(route()).toBe("/games/steam:570/keywords?days=7");
  expect(state()).toEqual({});
});

it.each(["invalid", "07", "7&days=30"])("does not request a malformed period %s until a valid selection", async raw => {
  open("/games/steam:570/events?days=" + raw);
  expect(screen.getByRole("alert")).toHaveTextContent("7일 또는 30일");
  expect(screen.queryByLabelText("연결된 공식 공지 패널")).toBeNull();
  expect(serviceApi.detail).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("관측 기간"), { target: { value: "30" } });
  expect(await screen.findByLabelText("연결된 공식 공지 패널")).toHaveTextContent('"days":30');
  expect(new URLSearchParams(route().split("?")[1]).getAll("days")).toEqual(["30"]);
});

it.each(["steam:0", "steam:4294967296", "invalid"])("rejects invalid game %s before requesting a source", async id => {
  open(`/games/${id}/events?days=7`);
  expect(screen.getByRole("status", { name: "게임 주소를 확인해 주세요." })).toBeVisible();
  expect(screen.queryByLabelText("연결된 공식 공지 패널")).toBeNull();
  expect(serviceApi.detail).not.toHaveBeenCalled();
});

it("loads an independent official announcement panel despite a game catalog failure", async () => {
  vi.mocked(serviceApi.detail).mockRejectedValue(new ApiError(503, "SOURCE_UNAVAILABLE"));
  open("/games/steam:570/events?days=7");
  expect(await screen.findByRole("alert")).toHaveTextContent("데이터를 불러오지 못했습니다");
  expect(screen.getByLabelText("연결된 공식 공지 패널")).toHaveTextContent('"appId":570');
  expect(screen.getByRole("link", { name: "Steam 공지 →" })).toBeVisible();
  fireEvent.change(screen.getByLabelText("관측 기간"), { target: { value: "30" } });
  expect(screen.getByLabelText("연결된 공식 공지 패널")).toHaveTextContent('"days":30');
});
