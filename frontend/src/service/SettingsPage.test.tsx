import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ThemeProvider } from "../theme/ThemeProvider";
import { SessionProvider, useSession } from "./SessionProvider";
import { SettingsPage } from "./SettingsPage";
import { ApiError, errorText, serviceApi, type Identity } from "./api";

const first: Identity = { kind: "USER", id: "11111111-1111-4111-8111-111111111111", emailVerified: false, authVersion: "1" };
const second: Identity = { ...first, id: "22222222-2222-4222-8222-222222222222" };
const oldCode = "SYNTHETIC_OLD_ACCOUNT_CODE";
let mounts = 0;
let securitySignal: AbortSignal | undefined;
let securityResponse: () => Promise<{ codes?: string[] }>;

function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: Error) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

function MountedSettings() {
  useEffect(() => { ++mounts; }, []);
  return <SettingsPage />;
}

function Slot() {
  const session = useSession();
  return <section data-testid="settings-host">
    {session.status === "authenticated" ? <MountedSettings /> : <output>{session.status}</output>}
  </section>;
}

async function open() {
  render(<MemoryRouter><SessionProvider><ThemeProvider><Slot /></ThemeProvider></SessionProvider></MemoryRouter>);
  await screen.findByRole("heading", { name: "first@example.test" });
}

async function focusAs(identity: Identity) {
  vi.mocked(serviceApi.me).mockResolvedValue(identity);
  await act(async () => { window.dispatchEvent(new Event("focus")); await Promise.resolve(); });
  await screen.findByRole("heading", { name: identity.id === first.id ? "first@example.test" : "second@example.test" });
}

beforeEach(() => {
  mounts = 0;
  securitySignal = undefined;
  securityResponse = async () => ({ codes: [oldCode] });
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED", "false");
  vi.spyOn(serviceApi, "me").mockResolvedValue(first);
  vi.spyOn(serviceApi, "settings").mockResolvedValue({ version: 0, values: { theme: "system" } });
  vi.spyOn(serviceApi, "request").mockImplementation((path, options) => {
    if (path === "/api/v1/me/account") return Promise.resolve({
      loginEmail: options?.account === first.id ? "first@example.test" : "second@example.test",
      emailVerified: false, accountStatus: "ACTIVE", createdAt: "2026-12-01T00:00:00Z",
    }) as Promise<never>;
    if (path === "/api/v1/auth/password" || path === "/api/v1/auth/recovery-codes") {
      securitySignal = options?.signal;
      return securityResponse() as Promise<never>;
    }
    throw new Error("Unexpected synthetic request");
  });
});

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it("clears passwords and recovery codes when focus changes to another USER without unmounting the route", async () => {
  await open();
  fireEvent.change(screen.getByLabelText("현재 비밀번호 확인"), { target: { value: "synthetic first password" } });
  fireEvent.click(screen.getByRole("button", { name: "복구코드 재발급" }));
  await screen.findByText(oldCode);
  fireEvent.change(screen.getByLabelText("현재 비밀번호", { exact: true }), { target: { value: "synthetic first password" } });
  fireEvent.change(screen.getByLabelText("새 비밀번호 (15~128자)"), { target: { value: "synthetic next password" } });
  fireEvent.change(screen.getByLabelText("현재 비밀번호 확인"), { target: { value: "synthetic first recovery password" } });
  const host = screen.getByTestId("settings-host");
  await focusAs(second);
  expect(mounts).toBe(1);
  expect(screen.getByTestId("settings-host")).toBe(host);
  expect(screen.getByLabelText("현재 비밀번호", { exact: true })).toHaveValue("");
  expect(screen.getByLabelText("새 비밀번호 (15~128자)")).toHaveValue("");
  expect(screen.getByLabelText("현재 비밀번호 확인")).toHaveValue("");
  expect(screen.queryByText(oldCode)).toBeNull();
  expect(screen.queryByText(/새 복구코드입니다/)).toBeNull();
});

it("clears secrets when the same USER returns with a new authentication version", async () => {
  await open();
  fireEvent.change(screen.getByLabelText("현재 비밀번호", { exact: true }), { target: { value: "synthetic old password" } });
  await focusAs({ ...first, authVersion: "2" });
  expect(mounts).toBe(1);
  expect(screen.getByLabelText("현재 비밀번호", { exact: true })).toHaveValue("");
});

it.each(["codes", "password"])("aborts pending %s work and ignores its late success after an account change", async kind => {
  const response = deferred<{ codes?: string[] }>();
  securityResponse = () => response.promise;
  await open();
  if (kind === "codes") {
    fireEvent.change(screen.getByLabelText("현재 비밀번호 확인"), { target: { value: "synthetic old password" } });
    fireEvent.click(screen.getByRole("button", { name: "복구코드 재발급" }));
  } else {
    fireEvent.change(screen.getByLabelText("현재 비밀번호", { exact: true }), { target: { value: "synthetic old password" } });
    fireEvent.change(screen.getByLabelText("새 비밀번호 (15~128자)"), { target: { value: "synthetic next password" } });
    fireEvent.click(screen.getByRole("button", { name: "비밀번호 변경" }));
  }
  const signal = securitySignal;
  expect(signal?.aborted).toBe(false);
  await focusAs(second);
  expect(signal?.aborted).toBe(true);
  const verified = vi.mocked(serviceApi.me).mock.calls.length;
  await act(async () => { response.resolve({ codes: [oldCode] }); await response.promise; });
  expect(serviceApi.me).toHaveBeenCalledTimes(verified);
  expect(screen.queryByText(oldCode)).toBeNull();
  expect(screen.queryByText(/새 복구코드입니다|비밀번호를 변경했습니다/)).toBeNull();
  expect(screen.getByRole("heading", { name: "second@example.test" })).toBeVisible();
  expect(screen.getByRole("button", { name: "비밀번호 변경" })).toBeEnabled();
});

it("ignores a late failure from the prior account", async () => {
  const response = deferred<{ codes?: string[] }>();
  securityResponse = () => response.promise;
  await open();
  fireEvent.change(screen.getByLabelText("현재 비밀번호 확인"), { target: { value: "synthetic old password" } });
  fireEvent.click(screen.getByRole("button", { name: "복구코드 재발급" }));
  await focusAs(second);
  const failure = new ApiError(400, "INVALID_REQUEST");
  await act(async () => { response.reject(failure); await response.promise.catch(() => {}); });
  expect(screen.queryByText(errorText(failure))).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("prevents duplicate security submissions while protecting the in-flight form", async () => {
  const response = deferred<{ codes?: string[] }>();
  securityResponse = () => response.promise;
  await open();
  const field = screen.getByLabelText("현재 비밀번호 확인");
  fireEvent.change(field, { target: { value: "synthetic current password" } });
  const form = field.closest("form")!;
  fireEvent.submit(form); fireEvent.submit(form);
  expect(vi.mocked(serviceApi.request).mock.calls.filter(([path]) => path === "/api/v1/auth/recovery-codes")).toHaveLength(1);
  expect(field).toBeDisabled();
  await act(async () => { response.resolve({ codes: [oldCode] }); await response.promise; });
  await waitFor(() => expect(screen.getByText(oldCode)).toBeVisible());
  expect(field).toBeEnabled();
});
