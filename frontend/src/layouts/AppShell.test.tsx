import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SessionProvider, useSession } from "../service/SessionProvider";
import { serviceApi } from "../service/api";
import { AppShell } from "./AppShell";

const admin = {
  kind: "ADMIN" as const,
  id: "11111111-1111-4111-8111-111111111111",
  emailVerified: false,
  authVersion: "1",
  adminGeneration: "4",
};

function Page() {
  const location = useLocation();
  const session = useSession();
  return <>
    <h1>{location.pathname + location.search}</h1>
    <p>{session.status === "authenticated" ? session.identity?.id : session.status}</p>
  </>;
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider>
        <Routes>
          <Route element={<AppShell service admin />}>
            <Route path="/admin/*" element={<Page />} />
          </Route>
          <Route element={<AppShell service />}>
            <Route path="*" element={<Page />} />
          </Route>
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  sessionStorage.clear();
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.spyOn(serviceApi, "me").mockResolvedValue(admin);
  vi.spyOn(serviceApi, "login");
  vi.spyOn(serviceApi, "logout");
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each(["/admin/users", "/admin/users/42", "/admin/members", "/admin/members/42"])(
  "marks only the member navigation at %s",
  async (path) => {
    renderAt(path);
    await screen.findByText(admin.id);
    expect(screen.getByRole("link", { name: "회원 조회" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "이용 현황" })).not.toHaveAttribute("aria-current");
  },
);

it.each(["/admin", "/admin/analytics"])("marks the overview at %s", async (path) => {
  renderAt(path);
  await screen.findByText(admin.id);
  expect(screen.getByRole("link", { name: "이용 현황" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "회원 조회" })).not.toHaveAttribute("aria-current");
});

it("keeps the same session while switching public and admin views", async () => {
  const user = userEvent.setup();
  renderAt("/admin/users");
  await screen.findByText(admin.id);
  await user.click(screen.getByRole("link", { name: "공개 게임 목록" }));
  expect(screen.getByRole("heading", { name: "/games" })).toBeVisible();
  expect(screen.getByRole("link", { name: "게임 탐색" })).toHaveAttribute("aria-current", "page");
  expect(screen.queryByRole("link", { name: "설정" })).toBeNull();
  await user.click(screen.getByRole("link", { name: "관리자 화면" }));
  expect(screen.getByRole("heading", { name: "/admin" })).toBeVisible();
  expect(screen.getByText(admin.id)).toBeVisible();
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
  expect(serviceApi.login).not.toHaveBeenCalled();
  expect(serviceApi.logout).not.toHaveBeenCalled();
});

it("uses an active client route for member settings and keeps game descendants selected", async () => {
  const user = userEvent.setup();
  vi.mocked(serviceApi.me).mockResolvedValue({ ...admin, kind: "USER" });
  renderAt("/games/steam:570");
  await screen.findByText(admin.id);
  expect(screen.getByRole("link", { name: "게임 탐색" })).toHaveAttribute("aria-current", "page");
  await user.click(screen.getByRole("link", { name: "설정" }));
  expect(screen.getByRole("heading", { name: "/settings" })).toBeVisible();
  expect(screen.getByRole("link", { name: "설정" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "게임 탐색" })).not.toHaveAttribute("aria-current");
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
});

it("waits for Korean input composition to finish before searching", async () => {
  renderAt("/games");
  await screen.findByText(admin.id);
  const input = screen.getByRole("searchbox", { name: "게임 검색" });
  fireEvent.change(input, { target: { value: "전략 게임" } });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(screen.getByRole("heading", { name: "/games" })).toBeVisible();
  fireEvent.keyDown(input, { key: "Enter", keyCode: 229 });
  expect(screen.getByRole("heading", { name: "/games" })).toBeVisible();
  fireEvent.keyDown(input, { key: "Enter" });
  const path = screen.getByRole("heading", { level: 1 }).textContent!;
  expect(new URLSearchParams(path.split("?")[1]).get("q")).toBe("전략 게임");
  expect(new URLSearchParams(path.split("?")[1]).get("page")).toBe("0");
});
