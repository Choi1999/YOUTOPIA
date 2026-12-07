import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SessionProvider, useSession } from "./SessionProvider";
import { ApiError, serviceApi, type Identity } from "./api";
let session: ReturnType<typeof useSession>;
const identity: Identity = { id: "synthetic", kind: "USER", emailVerified: false };
function Probe() { session = useSession(); return <output>{session.status}</output>; }
function deferred<T>() { let resolve!: (value: T) => void; let reject!: (reason: Error) => void;
  const promise = new Promise<T>((a,b) => { resolve=a; reject=b; }); return {promise,resolve,reject}; }
async function mount() {
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.spyOn(serviceApi, "me").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED"));
  const view = render(<SessionProvider><Probe /></SessionProvider>);
  await waitFor(() => expect(screen.getByText("guest")).toBeInTheDocument()); return view;
}
function Draft() {
  const active = useSession();
  return active.status === "authenticated" ? <input aria-label="작업 중인 질문" defaultValue="" /> : null;
}
async function mountAuthenticated(broadcast: typeof BroadcastChannel | undefined = undefined) {
  vi.stubGlobal("BroadcastChannel", broadcast);
  vi.spyOn(serviceApi, "me").mockResolvedValue(identity);
  const view = render(<SessionProvider><Probe /><Draft /></SessionProvider>);
  await waitFor(() => expect(screen.getByText("authenticated")).toBeInTheDocument());
  return view;
}
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
it("orders login then logout cookies and ignores login after logout intent", async () => {
  await mount(); const login = deferred<Identity>();
  vi.spyOn(serviceApi,"login").mockReturnValue(login.promise);
  const logout = vi.spyOn(serviceApi,"logout").mockResolvedValue(undefined);
  let first!: Promise<void>, second!: Promise<void>;
  act(() => { first=session.login("synthetic", "synthetic"); second=session.logout(); });
  await act(async () => { await Promise.resolve(); }); expect(logout).not.toHaveBeenCalled();
  expect(screen.getByText("checking")).toBeInTheDocument();
  await act(async () => { login.resolve(identity); await first; await second; });
  expect(screen.getByText("guest")).toBeInTheDocument(); expect(logout).toHaveBeenCalledOnce();
});
it("does not let refresh or focus replace an in-flight login", async () => {
  await mount(); const login=deferred<Identity>();
  vi.spyOn(serviceApi,"login").mockReturnValue(login.promise);
  let pending!: Promise<void>; act(() => { pending=session.login("synthetic","synthetic"); });
  await act(async () => { window.dispatchEvent(new Event("focus")); await session.refresh(); });
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
  await act(async () => { login.resolve(identity); await pending; });
  expect(screen.getByText("authenticated")).toBeInTheDocument();
});
it("rejects stale refresh after logout and continues queue after failure", async () => {
  await mount(); const refresh=deferred<Identity>(); vi.mocked(serviceApi.me).mockReturnValue(refresh.promise);
  vi.spyOn(serviceApi,"login").mockRejectedValue(new Error("synthetic failure"));
  vi.spyOn(serviceApi,"logout").mockResolvedValue(undefined);
  let old!: Promise<void>, failed!: Promise<void>, last!: Promise<void>;
  act(() => { old=session.refresh(); failed=session.login("synthetic","synthetic").catch(() => {}); last=session.logout(); });
  await act(async () => { await failed; await last; refresh.resolve(identity); await old; });
  expect(screen.getByText("guest")).toBeInTheDocument();
});
it("ignores completion after unmount", async () => {
  const view=await mount(); const login=deferred<Identity>(); vi.spyOn(serviceApi,"login").mockReturnValue(login.promise);
  let pending!: Promise<void>; act(() => { pending=session.login("synthetic","synthetic"); }); view.unmount();
  await act(async () => { login.resolve(identity); await pending; });
});
it("keeps the authenticated view, draft and generation stable while focus verifies the same identity", async () => {
  await mountAuthenticated();
  const previous = session.identity, generation = session.generation;
  fireEvent.change(screen.getByRole("textbox", { name: "작업 중인 질문" }), { target: { value: "입력하던 질문" } });
  const pending = deferred<Identity>(); vi.mocked(serviceApi.me).mockReturnValue(pending.promise);
  const changing = vi.fn(); window.addEventListener("youtopia-auth-changing", changing);
  try {
    act(() => window.dispatchEvent(new Event("focus")));
    expect(session.status).toBe("authenticated"); expect(session.identity).toBe(previous);
    expect(session.generation).toBe(generation);
    expect(screen.getByRole("textbox")).toHaveValue("입력하던 질문");
    await act(async () => { pending.resolve({ ...identity }); await pending.promise; });
    expect(session.identity).toBe(previous); expect(session.generation).toBe(generation);
    expect(screen.getByRole("textbox")).toHaveValue("입력하던 질문");
    expect(changing).not.toHaveBeenCalled();
  } finally { window.removeEventListener("youtopia-auth-changing", changing); }
});
it("does not erase persisted user state before the initial identity is verified", async () => {
  const changing = vi.fn(); window.addEventListener("youtopia-auth-changing", changing);
  try {
    await mountAuthenticated();
    expect(changing).not.toHaveBeenCalled();
  } finally { window.removeEventListener("youtopia-auth-changing", changing); }
});
it("invalidates user data when focus detects another identity or authentication version", async () => {
  await mountAuthenticated();
  for (const changed of [
    { ...identity, id: "another-synthetic-user" },
    { ...identity, kind: "ADMIN" as const },
    { ...identity, emailVerified: true },
    { ...identity, authVersion: "2" },
    { ...identity, authVersion: "2", adminGeneration: "4" },
  ]) {
    const generation = session.generation;
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "이전 계정 질문" } });
    const changing = vi.fn(); window.addEventListener("youtopia-auth-changing", changing);
    vi.mocked(serviceApi.me).mockResolvedValue(changed);
    try {
      await act(async () => { window.dispatchEvent(new Event("focus")); await Promise.resolve(); });
      expect(session.identity).toEqual(changed); expect(session.generation).toBe(generation + 1);
      expect(changing).toHaveBeenCalledOnce();
    } finally { window.removeEventListener("youtopia-auth-changing", changing); }
  }
});
it("clears authenticated user data on a focus 401 or unavailable response", async () => {
  await mountAuthenticated();
  for (const error of [new ApiError(401, "UNAUTHENTICATED"), new Error("synthetic unavailable")]) {
    const generation = session.generation;
    const pending = deferred<Identity>(); vi.mocked(serviceApi.me).mockReturnValue(pending.promise);
    const changing = vi.fn(); window.addEventListener("youtopia-auth-changing", changing);
    try {
      act(() => window.dispatchEvent(new Event("focus")));
      expect(session.status).toBe("authenticated");
      await act(async () => { pending.reject(error); await pending.promise.catch(() => {}); });
      expect(session.status).toBe(error instanceof ApiError ? "guest" : "unavailable");
      expect(session.identity).toBeNull(); expect(session.generation).toBe(generation + 1);
      expect(screen.queryByRole("textbox")).not.toBeInTheDocument(); expect(changing).toHaveBeenCalledOnce();
    } finally { window.removeEventListener("youtopia-auth-changing", changing); }
    vi.mocked(serviceApi.me).mockResolvedValue(identity);
    await act(async () => { await session.refresh(); });
  }
});
it("ignores older focus success and failure after a newer unchanged verification", async () => {
  await mountAuthenticated(); const previous = session.identity, generation = session.generation;
  for (const failOlder of [false, true]) {
    const older = deferred<Identity>(), newer = deferred<Identity>();
    vi.mocked(serviceApi.me).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise);
    act(() => { window.dispatchEvent(new Event("focus")); window.dispatchEvent(new Event("focus")); });
    await act(async () => { newer.resolve({ ...identity }); await newer.promise; });
    await act(async () => {
      if (failOlder) older.reject(new ApiError(401, "UNAUTHENTICATED"));
      else older.resolve({ ...identity, id: "stale-account" });
      await older.promise.catch(() => {});
    });
    expect(session.status).toBe("authenticated"); expect(session.identity).toBe(previous);
    expect(session.generation).toBe(generation);
  }
});
it("does not restore an account from focus after logout intent", async () => {
  await mountAuthenticated(); const pending = deferred<Identity>();
  vi.mocked(serviceApi.me).mockReturnValue(pending.promise);
  vi.spyOn(serviceApi, "logout").mockResolvedValue(undefined);
  act(() => window.dispatchEvent(new Event("focus")));
  await act(async () => { await session.logout(); });
  const generation = session.generation;
  await act(async () => { pending.resolve(identity); await pending.promise; });
  expect(session.status).toBe("guest"); expect(session.identity).toBeNull();
  expect(session.generation).toBe(generation);
});
it("clears immediately on unauthorized events and ignores prior background results", async () => {
  await mountAuthenticated(); const older = deferred<Identity>(), current = deferred<Identity>();
  vi.mocked(serviceApi.me).mockReturnValueOnce(older.promise).mockReturnValueOnce(current.promise);
  const generation = session.generation;
  act(() => window.dispatchEvent(new Event("focus")));
  act(() => window.dispatchEvent(new Event("youtopia-session-changed")));
  expect(session.status).toBe("checking"); expect(session.identity).toBeNull();
  expect(session.generation).toBe(generation + 1);
  await act(async () => { await Promise.resolve(); current.reject(new ApiError(401, "UNAUTHENTICATED")); await current.promise.catch(() => {}); });
  await act(async () => { older.resolve(identity); await older.promise; });
  expect(session.status).toBe("guest"); expect(session.identity).toBeNull();
});
it("invalidates a login on cross-tab auth change and waits for cookie mutations before verification", async () => {
  let channel!: { onmessage: ((event: MessageEvent) => void) | null; postMessage: ReturnType<typeof vi.fn>; close: ReturnType<typeof vi.fn> };
  class Channel {
    onmessage: ((event: MessageEvent) => void) | null = null;
    postMessage = vi.fn(); close = vi.fn();
    constructor() { channel = this; }
  }
  await mountAuthenticated(Channel as unknown as typeof BroadcastChannel);
  const login = deferred<Identity>(), checked = deferred<Identity>();
  vi.spyOn(serviceApi, "login").mockReturnValue(login.promise);
  vi.mocked(serviceApi.me).mockReturnValue(checked.promise);
  let pending!: Promise<void>; act(() => { pending = session.login("synthetic", "synthetic"); });
  const generation = session.generation;
  act(() => channel.onmessage?.(new MessageEvent("message", { data: "changed" })));
  expect(session.status).toBe("checking"); expect(session.identity).toBeNull();
  expect(session.generation).toBe(generation + 1);
  expect(serviceApi.me).toHaveBeenCalledTimes(1);
  await act(async () => { login.resolve(identity); await pending; });
  expect(session.status).toBe("checking"); expect(session.identity).toBeNull();
  expect(serviceApi.me).toHaveBeenCalledTimes(2);
  const another = { ...identity, id: "verified-cross-tab-account" };
  await act(async () => { checked.resolve(another); await checked.promise; });
  expect(session.identity).toEqual(another); expect(session.status).toBe("authenticated");
});
