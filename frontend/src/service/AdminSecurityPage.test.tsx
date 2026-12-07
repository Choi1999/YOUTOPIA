import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, serviceApi, type Identity } from "./api";
import { ServiceApp } from "./ServiceApp";

const admin: Identity = { kind: "ADMIN", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1", adminGeneration: "1" };
const nextAdmin: Identity = { ...admin, id: "22222222-2222-4222-8222-222222222222" };
const outcome = { operationId: "33333333-3333-4333-8333-333333333333", recoverUntil: null, replay: false };
const currentPassword = "synthetic current password";
const newPassword = "synthetic replacement password";
let securitySignal: AbortSignal | undefined;
let respond: () => Promise<unknown>;

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}
async function open(strict = false) {
  window.history.replaceState({}, "", "/admin/security");
  const mounted = render(strict ? <StrictMode><ServiceApp /></StrictMode> : <ServiceApp />);
  await screen.findByRole("heading", { name: "관리자 계정 · 보안" });
  return mounted;
}
function fill(next = newPassword, confirmation = next) {
  fireEvent.change(screen.getByLabelText("현재 비밀번호", { exact: true }), { target: { value: currentPassword } });
  fireEvent.change(screen.getByLabelText("새 비밀번호 (15~128자)"), { target: { value: next } });
  fireEvent.change(screen.getByLabelText("새 비밀번호 확인"), { target: { value: confirmation } });
}
function submit() { fireEvent.submit(screen.getByRole("form", { name: "관리자 비밀번호 변경" })); }
function passwordCalls() { return vi.mocked(serviceApi.request).mock.calls.filter(([path]) => path === "/api/v1/admin/auth/password"); }

beforeEach(() => {
  securitySignal = undefined;
  respond = async () => outcome;
  sessionStorage.clear(); localStorage.clear();
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "me").mockResolvedValue(admin);
  vi.spyOn(serviceApi, "login").mockResolvedValue({ ...admin, authVersion: "2" });
  vi.spyOn(serviceApi, "logout");
  vi.spyOn(serviceApi, "settings").mockResolvedValue({ version: 0, values: { theme: "system" } });
  vi.spyOn(serviceApi, "request").mockImplementation((path, options) => {
    if (path === "/api/v1/admin/auth/password") {
      securitySignal = options?.signal;
      return respond() as Promise<never>;
    }
    throw new Error("Unexpected synthetic request");
  });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it("exposes administrator security without normal-member recovery controls", async () => {
  await open();
  expect(screen.getByRole("link", { name: "관리자 보안" })).toHaveAttribute("aria-current", "page");
  expect(screen.queryByText(/복구코드/)).toBeNull();
  expect(screen.getByLabelText("현재 비밀번호", { exact: true })).toHaveAttribute("type", "password");
  expect(screen.getByLabelText("새 비밀번호 (15~128자)")).toHaveAttribute("autoComplete", "new-password");
  expect(passwordCalls()).toHaveLength(0);
});

it.each(["too short", "가".repeat(129)])("rejects passwords outside the Unicode length policy without sending %s", async password => {
  await open(); fill(password); submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("새 비밀번호는 15~128자로 입력해 주세요.");
  expect(passwordCalls()).toHaveLength(0);
});

it("requires matching confirmation before sending any change", async () => {
  await open(); fill(newPassword, "synthetic different confirmation"); submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("새 비밀번호가 서로 일치하지 않습니다.");
  expect(passwordCalls()).toHaveLength(0);
});

it.each([outcome.operationId, "d3133f61-5e24-4175-5d6d-382fc1e60476"])("accepts Java operation UUID %s and clears authentication only after confirmed success", async operationId => {
  const result = deferred<unknown>(); respond = () => result.promise;
  await open(); fill("🎮".repeat(15)); submit(); submit();
  expect(passwordCalls()).toHaveLength(1);
  const [path, options] = passwordCalls()[0];
  expect(path).toBe("/api/v1/admin/auth/password");
  expect(options).toMatchObject({ method: "POST", account: admin.id, signal: expect.any(AbortSignal), body: {
    requestKey: expect.stringMatching(/^[0-9a-f-]{36}$/), currentPassword, newPassword: "🎮".repeat(15),
  } });
  expect(screen.getByRole("button", { name: "관리자 비밀번호 변경" })).toBeDisabled();
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  await act(async () => result.resolve({ ...outcome, operationId }));
  await screen.findByText("비밀번호를 변경했습니다. 새 비밀번호로 다시 로그인해 주세요.");
  expect(window.location.pathname).toBe("/admin/login");
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveValue("");
  expect(screen.queryByLabelText("현재 비밀번호", { exact: true })).toBeNull();
  expect(serviceApi.logout).not.toHaveBeenCalled();
  expect(sessionStorage.getItem("password")).toBeNull();
  expect(Object.values(localStorage).join("")).not.toContain(currentPassword);
  fireEvent.change(screen.getByLabelText("관리자 로그인명"), { target: { value: "synthetic-operator" } });
  fireEvent.change(screen.getByLabelText("비밀번호", { exact: true }), { target: { value: newPassword } });
  fireEvent.click(screen.getByRole("button", { name: "로그인" }));
  await screen.findByRole("heading", { name: "관리자 계정 · 보안" });
  expect(window.location.pathname).toBe("/admin/security");
});

it("keeps the current session and shows a precise wrong-current-password error", async () => {
  respond = async () => { throw new ApiError(401, "INVALID_CREDENTIALS"); };
  await open(); fill(); submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("현재 비밀번호가 올바른지 확인해 주세요.");
  expect(window.location.pathname).toBe("/admin/security");
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
  expect(serviceApi.logout).not.toHaveBeenCalled();
});

it("keeps the confirmed success notice through StrictMode effect replay while session verification is pending", async () => {
  const result = deferred<unknown>(); respond = () => result.promise;
  const checked = deferred<Identity>();
  await open(true); fill(); submit();
  const checks = vi.mocked(serviceApi.me).mock.calls.length;
  vi.mocked(serviceApi.me).mockReturnValue(checked.promise);
  await act(async () => result.resolve(outcome));
  await waitFor(() => expect(serviceApi.me).toHaveBeenCalledTimes(checks + 1));
  await act(async () => checked.reject(new ApiError(401, "AUTHENTICATION_REQUIRED")));
  await screen.findByLabelText("관리자 로그인명");
  expect(window.location.pathname).toBe("/admin/login");
  expect(screen.getByText("비밀번호를 변경했습니다. 새 비밀번호로 다시 로그인해 주세요.")).toBeVisible();
  expect(window.history.state.usr).toMatchObject({ from: "/admin/security", passwordChanged: true });
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveValue("");
  expect(passwordCalls()).toHaveLength(1);
});

it("creates a new request key for edited input after a definitive policy rejection", async () => {
  respond = async () => { throw new ApiError(400, "PASSWORD_POLICY_VIOLATION"); };
  await open(); fill(); submit();
  await screen.findByText("새 비밀번호가 보안 기준을 충족하지 못했습니다. 다른 비밀번호를 입력해 주세요.");
  const firstKey = (passwordCalls()[0][1]?.body as { requestKey: string }).requestKey;
  fill("synthetic different replacement"); submit();
  await waitFor(() => expect(passwordCalls()).toHaveLength(2));
  expect((passwordCalls()[1][1]?.body as { requestKey: string }).requestKey).not.toBe(firstKey);
});

it.each([new ApiError(0, "NETWORK_UNAVAILABLE"), new ApiError(503, "SECURITY_OPERATION_PENDING")])("never retries an ambiguous result or preserves password inputs", async error => {
  respond = async () => { throw error; };
  await open(); fill(); submit();
  await screen.findByRole("button", { name: "세션 확인 후 다시 로그인" });
  expect(screen.getByLabelText("현재 비밀번호", { exact: true })).toHaveValue("");
  expect(screen.getByLabelText("새 비밀번호 (15~128자)")).toHaveValue("");
  expect(screen.getByRole("button", { name: "관리자 비밀번호 변경" })).toBeDisabled();
  submit(); expect(passwordCalls()).toHaveLength(1);
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
  vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(401, "AUTHENTICATION_REQUIRED"));
  fireEvent.click(screen.getByRole("button", { name: "세션 확인 후 다시 로그인" }));
  await screen.findByLabelText("관리자 로그인명");
  expect(screen.queryByText("비밀번호를 변경했습니다. 새 비밀번호로 다시 로그인해 주세요.")).toBeNull();
});

it("rejects malformed success metadata without claiming the password was changed", async () => {
  respond = async () => ({ replay: false });
  await open(); fill(); submit();
  await screen.findByRole("button", { name: "세션 확인 후 다시 로그인" });
  expect(window.location.pathname).toBe("/admin/security");
  expect(screen.queryByText("비밀번호를 변경했습니다. 새 비밀번호로 다시 로그인해 주세요.")).toBeNull();
});

it.each([nextAdmin, { ...admin, authVersion: "2" }, { ...admin, adminGeneration: "2" }])("aborts pending work and clears secrets when administrator identity changes", async identity => {
  const result = deferred<unknown>(); respond = () => result.promise;
  await open(); fill(); submit();
  vi.mocked(serviceApi.me).mockResolvedValue(identity);
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  await waitFor(() => expect(securitySignal?.aborted).toBe(true));
  expect(screen.getByLabelText("현재 비밀번호", { exact: true })).toHaveValue("");
  expect(screen.getByLabelText("새 비밀번호 확인")).toHaveValue("");
  await act(async () => result.resolve(outcome));
  expect(window.location.pathname).toBe("/admin/security");
  expect(serviceApi.me).toHaveBeenCalledTimes(2);
});

it("aborts an unmounted request and ignores its late success", async () => {
  const result = deferred<unknown>(); respond = () => result.promise;
  const mounted = await open(); fill(); submit(); mounted.unmount();
  expect(securitySignal?.aborted).toBe(true);
  await act(async () => result.resolve(outcome));
  expect(window.location.pathname).toBe("/admin/security");
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
});

it("denies normal members and sends no administrator mutation", async () => {
  vi.mocked(serviceApi.me).mockResolvedValue({ ...admin, kind: "USER" });
  window.history.replaceState({}, "", "/admin/security"); render(<ServiceApp />);
  await screen.findByRole("heading", { name: "접근 권한이 없습니다." });
  expect(screen.queryByLabelText("현재 비밀번호", { exact: true })).toBeNull();
  expect(passwordCalls()).toHaveLength(0);
});
