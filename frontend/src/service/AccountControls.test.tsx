import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router-dom";
import type { ComponentProps, ReactNode } from "react";
import { AccountControls } from "./AccountControls";
import { ApiError, errorText } from "./api";
import { ServiceSessionContext } from "./SessionProvider";
import { LoginPage } from "../pages/auth/LoginPage";
import { ThemeProvider } from "../theme/ThemeProvider";

type Session = NonNullable<ComponentProps<typeof ServiceSessionContext.Provider>["value"]>;
const member = { kind: "USER" as const, id: "11111111-1111-4111-8111-111111111111", emailVerified: false };
const admin = { kind: "ADMIN" as const, id: "22222222-2222-4222-8222-222222222222", emailVerified: false };

function session(status: Session["status"] = "guest", kind: "USER" | "ADMIN" = "USER"): Session {
  return { status, identity: status === "authenticated" ? kind === "ADMIN" ? admin : member : null,
    generation: 1, refresh: vi.fn(async () => {}), login: vi.fn(async () => {}), logout: vi.fn(async () => {}) };
}
function Location() {
  const location = useLocation();
  return <><output aria-label="현재 경로">{location.pathname + location.search}</output>
    <output aria-label="돌아갈 경로">{JSON.stringify(location.state)}</output></>;
}
function Fixture({ value, children, path = "/games?days=7" }: { value: Session; children?: ReactNode; path?: string }) {
  return <MemoryRouter initialEntries={[path]}><ServiceSessionContext.Provider value={value}>
    {children ?? <AccountControls />}<Location />
  </ServiceSessionContext.Provider></MemoryRouter>;
}
beforeEach(() => { vi.stubGlobal("BroadcastChannel", undefined); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("offers both real login realms to guests and keeps the public return path", () => {
  const value = session();
  render(<Fixture value={value} />);
  expect(screen.getByRole("link", { name: "로그인" })).toHaveAttribute("href", "/login");
  fireEvent.click(screen.getByRole("link", { name: "관리자 로그인" }));
  expect(screen.getByLabelText("현재 경로")).toHaveTextContent("/admin/login");
  expect(screen.getByLabelText("돌아갈 경로")).toHaveTextContent('"from":"/games?days=7"');
  expect(value.login).not.toHaveBeenCalled();expect(value.logout).not.toHaveBeenCalled();
});

it.each(["USER", "ADMIN"] as const)("waits for real %s logout before changing realms and ignores duplicate clicks", async kind => {
  const value = session("authenticated", kind);
  let finish!: () => void;
  vi.mocked(value.logout).mockReturnValue(new Promise<void>(resolve => { finish = resolve; }));
  render(<Fixture value={value} />);
  expect(screen.getByText(kind === "ADMIN" ? "관리자 계정" : "일반 회원 계정")).toBeVisible();
  const button = screen.getByRole("button", { name: kind === "ADMIN" ? "일반 계정으로 전환" : "관리자 계정으로 전환" });
  fireEvent.click(button);fireEvent.click(button);
  expect(value.logout).toHaveBeenCalledTimes(1);
  expect(button).toBeDisabled();
  expect(screen.getByLabelText("현재 경로")).toHaveTextContent("/games?days=7");
  await act(async () => { finish(); });
  expect(screen.getByLabelText("현재 경로")).toHaveTextContent(kind === "ADMIN" ? "/login" : "/admin/login");
  expect(screen.getByLabelText("돌아갈 경로")).toHaveTextContent("null");
  expect(value.login).not.toHaveBeenCalled();expect(value.identity?.kind).toBe(kind);
});

it("keeps the current URL and exposes the failure when server logout fails", async () => {
  const value = session("authenticated", "ADMIN"), failure = new ApiError(503, "SERVICE_UNAVAILABLE");
  vi.mocked(value.logout).mockRejectedValue(failure);
  render(<Fixture value={value} />);
  fireEvent.click(screen.getByRole("button", { name: "일반 계정으로 전환" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(errorText(failure));
  expect(screen.getByLabelText("현재 경로")).toHaveTextContent("/games?days=7");
  expect(screen.getByRole("button", { name: "일반 계정으로 전환" })).toBeEnabled();
  expect(value.login).not.toHaveBeenCalled();
});

it("offers a session recheck while the account is unavailable", () => {
  const value = session("unavailable");
  render(<Fixture value={value} />);
  expect(screen.queryByRole("link", { name: "관리자 로그인" })).toBeNull();
  expect(screen.queryByRole("button", { name: "관리자 계정으로 전환" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "계정 다시 확인" }));
  expect(value.refresh).toHaveBeenCalledTimes(1);expect(value.logout).not.toHaveBeenCalled();
});

it("clears passwords and dialogs when the login realm changes and uses separate remembered logins", async () => {
  const value = session();
  localStorage.setItem("youtopia-login-email", "synthetic-member@example.test");
  localStorage.setItem("youtopia-admin-login", "synthetic-operator");
  function page(adminRealm = false) {
    return <Fixture value={value}><ThemeProvider><LoginPage service admin={adminRealm} /></ThemeProvider></Fixture>;
  }
  const view = render(page());
  expect(screen.getByRole("navigation", { name: "로그인 계정 선택" })).toBeVisible();
  expect(screen.getByRole("link", { name: "일반 회원 로그인" })).toHaveAttribute("aria-current", "page");
  expect(await screen.findByLabelText("이메일 주소")).toHaveValue("synthetic-member@example.test");
  fireEvent.change(screen.getByLabelText("비밀번호", { exact: true }), { target: { value: "synthetic private password" } });
  fireEvent.click(screen.getByRole("button", { name: "비밀번호 보기" }));
  fireEvent.click(screen.getByRole("button", { name: "비밀번호 찾기" }));
  expect(screen.getByRole("dialog")).toBeVisible();
  view.rerender(page(true));
  expect(await screen.findByLabelText("관리자 로그인명")).toHaveValue("synthetic-operator");
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveValue("");
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveAttribute("type", "password");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("button", { name: "비밀번호 찾기" })).toBeNull();
  expect(screen.queryByRole("button", { name: "회원가입하기" })).toBeNull();
  expect(screen.getByRole("link", { name: "관리자 전용 로그인" })).toHaveAttribute("aria-current", "page");
  view.rerender(page());
  await waitFor(() => expect(screen.getByLabelText("이메일 주소")).toHaveValue("synthetic-member@example.test"));
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveValue("");
  expect(value.login).not.toHaveBeenCalled();
});

it("does not submit a second login or follow a realm link while login is pending", async () => {
  const value = session();
  let finish!: () => void;
  vi.mocked(value.login).mockReturnValue(new Promise<void>(resolve => { finish = resolve; }));
  render(<Fixture value={value} path="/login"><ThemeProvider><LoginPage service /></ThemeProvider></Fixture>);
  fireEvent.change(screen.getByLabelText("이메일 주소"), { target: { value: "synthetic@example.test" } });
  fireEvent.change(screen.getByLabelText("비밀번호", { exact: true }), { target: { value: "synthetic private password" } });
  fireEvent.click(screen.getByRole("button", { name: "로그인" }));
  fireEvent.submit(screen.getByRole("tabpanel"));
  fireEvent.click(screen.getByRole("link", { name: "관리자 전용 로그인" }));
  expect(value.login).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("현재 경로")).toHaveTextContent("/login");
  await act(async () => { finish(); });
});
