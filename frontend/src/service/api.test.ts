import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, errorText, ServiceApi } from "./api";
const response = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", "Retry-After": "30" },
  });
afterEach(() => vi.useRealTimers());
it("distinguishes an unverified generated answer from missing source data and an ambiguous timeout", () => {
  expect(errorText(new ApiError(503, "CHAT_PROVIDER_RESPONSE"))).toContain("답변의 형식이나 근거");
  expect(errorText(new ApiError(503, "CHAT_PROVIDER_RESPONSE"))).toContain("준비된 자료는 확인");
  expect(errorText(new ApiError(503, "CHAT_PROVIDER_TIMEOUT"))).toContain("완료 여부");
  expect(errorText(new ApiError(503, "CHAT_PROVIDER_TIMEOUT"))).toContain("자동으로 다시 요청하지 않습니다");
  expect(errorText(new ApiError(503, "CHAT_PROVIDER_AUTH"))).not.toContain("데이터를 불러오지 못했습니다");
  expect(errorText(new ApiError(503, "CHAT_TOTAL_LIMIT"))).toContain("호출 한도");
});
describe("same-origin session API contract", () => {
  it.each(["/api/v1/auth/password", "/api/v1/admin/auth/password"])("preserves an authenticated session after a wrong current password at %s", async path => {
    const changed = vi.fn();
    window.addEventListener("youtopia-session-changed", changed);
    try {
      const fetcher = vi.fn<typeof fetch>().mockImplementation(async url => url === "/api/v1/auth/csrf"
        ? response({ token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" })
        : response({ code: "INVALID_CREDENTIALS" }, 401));
      await expect(new ServiceApi(fetcher).request(path, { method: "POST", account: "synthetic-admin", body: {} }))
        .rejects.toMatchObject({ status: 401, code: "INVALID_CREDENTIALS" });
      expect(changed).not.toHaveBeenCalled();
      expect(fetcher.mock.calls[1][1]?.headers).toMatchObject({ "X-CSRF-TOKEN": "synthetic-csrf", "X-Youtopia-Account": "synthetic-admin" });
    } finally { window.removeEventListener("youtopia-session-changed", changed); }
  });
  it.each(["/api/v1/auth/password", "/api/v1/admin/auth/password", "/api/v1/me/settings"])("invalidates expired sessions after a genuine401 at %s", async path => {
    const changed = vi.fn();
    window.addEventListener("youtopia-session-changed", changed);
    try {
      const fetcher = vi.fn<typeof fetch>().mockImplementation(async url => url === "/api/v1/auth/csrf"
        ? response({ token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" })
        : response({ code: "AUTHENTICATION_REQUIRED" }, 401));
      await expect(new ServiceApi(fetcher).request(path, { method: "POST", body: {} })).rejects.toMatchObject({ status: 401 });
      expect(changed).toHaveBeenCalledTimes(1);
    } finally { window.removeEventListener("youtopia-session-changed", changed); }
  });
  it("fetches current session CSRF before each write without using bearer tokens", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        response({ token: "synthetic-csrf", headerName: "X-CSRF-TOKEN" }),
      )
      .mockResolvedValueOnce(response({ kind: "USER", id: "synthetic-user" }));
    await new ServiceApi(fetcher).login(
      "fake@example.invalid",
      "synthetic test password",
    );
    expect(fetcher.mock.calls[0][0]).toBe("/api/v1/auth/csrf");
    const options = fetcher.mock.calls[1][1]!;
    expect(options.credentials).toBe("same-origin");
    expect(options.headers).toMatchObject({ "X-CSRF-TOKEN": "synthetic-csrf" });
    expect(options.headers).not.toHaveProperty("Authorization");
    expect(String(fetcher.mock.calls[0][0])).not.toContain("password");
  });
  it("does not send a mutation after an invalid CSRF response", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValue(response({ token: "x", headerName: "Authorization" }));
    await expect(new ServiceApi(fetcher).logout()).rejects.toMatchObject({
      code: "INVALID_RESPONSE",
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("shares concurrent CSRF initialization after login, then refetches for a later write", async () => {
    let release!: (value: Response) => void;
    const firstAuthenticatedToken = new Promise<Response>(resolve => { release = resolve; });
    let csrfReads = 0;
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (path, options) => {
      if (path === "/api/v1/auth/csrf") {
        ++csrfReads;
        if (csrfReads === 2) return firstAuthenticatedToken;
        return response({ token: csrfReads === 1 ? "before-login" : "later-token", headerName: "X-CSRF-TOKEN" });
      }
      if (path === "/api/v1/admin/auth/login") return response({ kind: "ADMIN", id: "synthetic-admin" });
      const expected = path === "/api/v1/auth/logout" ? "later-token" : "after-login";
      expect(options?.headers).toMatchObject({ "X-CSRF-TOKEN": expected });
      return response({ prepared: true });
    });
    const api = new ServiceApi(fetcher);
    await api.login("synthetic-operator", "synthetic test password", true);
    const activity = api.request("/api/v1/auth/activity", { method: "POST", body: {}, account: "synthetic-admin" });
    const context = api.request("/api/v1/review-insights/chat/context", { method: "POST", body: { questionId: "SUMMARY" }, account: "synthetic-admin" });
    expect(csrfReads).toBe(2);
    expect(fetcher.mock.calls.filter(([, options]) => options?.method === "POST")).toHaveLength(1);
    release(response({ token: "after-login", headerName: "X-CSRF-TOKEN" }));
    await Promise.all([activity, context]);
    await api.logout();
    expect(csrfReads).toBe(3);
    for (const path of ["/api/v1/auth/activity", "/api/v1/review-insights/chat/context", "/api/v1/auth/logout"])
      expect(fetcher.mock.calls.filter(([url]) => url === path)).toHaveLength(1);
  });
  it("cancels one waiting mutation without cancelling another consumer's CSRF initialization", async () => {
    let release!: (value: Response) => void;
    const token = new Promise<Response>(resolve => { release = resolve; });
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async path =>
      path === "/api/v1/auth/csrf" ? token : response({ prepared: true }));
    const api = new ServiceApi(fetcher), cancel = new AbortController();
    const cancelled = api.request("/api/v1/auth/activity", { method: "POST", signal: cancel.signal });
    const rejected = expect(cancelled).rejects.toMatchObject({ name: "AbortError" });
    const active = api.request("/api/v1/market-insights/chat/context", { method: "POST", body: {} });
    cancel.abort();
    await rejected;
    expect(fetcher.mock.calls[0][1]?.signal?.aborted).toBe(false);
    release(response({ token: "shared-token", headerName: "X-CSRF-TOKEN" }));
    await active;
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(["/api/v1/auth/csrf", "/api/v1/market-insights/chat/context"]);
    expect(fetcher.mock.calls[1][1]?.headers).toMatchObject({ "X-CSRF-TOKEN": "shared-token" });
  });
  it("clears a failed shared CSRF acquisition without sending or retrying mutations", async () => {
    let release!: (value: Response) => void;
    const token = new Promise<Response>(resolve => { release = resolve; });
    const fetcher = vi.fn<typeof fetch>()
      .mockReturnValueOnce(token)
      .mockResolvedValueOnce(response({ token: "recovered-token", headerName: "X-CSRF-TOKEN" }))
      .mockResolvedValueOnce(response({ prepared: true }));
    const api = new ServiceApi(fetcher);
    const first = api.request("/api/v1/auth/activity", { method: "POST" });
    const second = api.request("/api/v1/review-insights/chat/context", { method: "POST" });
    const failures = Promise.allSettled([first, second]);
    release(response({ code: "SOURCE_UNAVAILABLE" }, 503));
    expect(await failures).toEqual([
      expect.objectContaining({ status: "rejected", reason: expect.objectContaining({ status: 503 }) }),
      expect.objectContaining({ status: "rejected", reason: expect.objectContaining({ status: 503 }) }),
    ]);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await api.request("/api/v1/market-insights/chat/context", { method: "POST" });
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls.filter(([, options]) => options?.method === "POST")).toHaveLength(1);
  });
  it("keeps 429 and Retry-After without automatically replaying a mutation", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        response({ token: "test", headerName: "X-CSRF-TOKEN" }),
      )
      .mockResolvedValueOnce(response({ code: "RATE_LIMITED" }, 429));
    await expect(
      new ServiceApi(fetcher).saveTheme(
        "00000000-0000-0000-0000-000000000001",
        2,
        "dark",
      ),
    ).rejects.toMatchObject({ status: 429, retryAfter: "30" });
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[1][1]?.headers).toHaveProperty(
      "X-Youtopia-Account",
    );
  });
  it("does not turn a source failure or malformed response into an empty list", async () => {
    const failing = new ServiceApi(
      vi
        .fn<typeof fetch>()
        .mockResolvedValue(response({ code: "SOURCE_UNAVAILABLE" }, 503)),
    );
    await expect(failing.games(new URLSearchParams())).rejects.toBeInstanceOf(
      ApiError,
    );
    const malformed = new ServiceApi(
      vi.fn<typeof fetch>().mockResolvedValue(response({ items: [] })),
    );
    await expect(malformed.games(new URLSearchParams())).rejects.toMatchObject({
      code: "INVALID_RESPONSE",
    });
  });
  it("cancels a timed-out request and reports it without retries", async () => {
    vi.useFakeTimers();
    const fetcher = vi
      .fn<typeof fetch>()
      .mockImplementation(
        (_url, options) =>
          new Promise((_resolve, reject) =>
            options!.signal!.addEventListener("abort", () =>
              reject(new DOMException("cancelled", "AbortError")),
            ),
          ),
      );
    const request = new ServiceApi(fetcher, 20).me();
    const assertion = expect(request).rejects.toMatchObject({
      code: "REQUEST_TIMEOUT",
    });
    await vi.advanceTimersByTimeAsync(21);
    await assertion;
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each([200,503])("preserves a timeout while reading a %s response body",async status=>{
    vi.useFakeTimers();
    const fetcher=vi.fn<typeof fetch>().mockImplementation(async(_url,options)=>({
      ok:status===200,status,headers:new Headers(),
      json:()=>new Promise((_resolve,reject)=>options!.signal!.addEventListener("abort",()=>reject(new DOMException("body cancelled","AbortError")),{once:true})),
    }) as Response);
    const request=new ServiceApi(fetcher,20).request("/api/v1/games");
    const assertion=expect(request).rejects.toMatchObject({code:"REQUEST_TIMEOUT"});
    await vi.advanceTimersByTimeAsync(21);await assertion;
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("preserves explicit cancellation after response headers without turning it into invalid JSON",async()=>{
    const cancel=new AbortController();let bodyStarted!:()=>void;
    const ready=new Promise<void>(resolve=>{bodyStarted=resolve;});
    const fetcher=vi.fn<typeof fetch>().mockImplementation(async(_url,options)=>({
      ok:true,status:200,headers:new Headers(),json:()=>{bodyStarted();return new Promise((_resolve,reject)=>options!.signal!.addEventListener("abort",()=>reject(new DOMException("cancelled","AbortError")),{once:true}));},
    }) as Response);
    const request=new ServiceApi(fetcher).request("/api/v1/games",{signal:cancel.signal});
    const assertion=expect(request).rejects.toMatchObject({name:"AbortError"});
    await ready;cancel.abort();await assertion;expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("refuses arbitrary origins and keeps native identifiers encoded", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(response({}));
    const api = new ServiceApi(fetcher);
    await expect(api.request("https://example.invalid/api")).rejects.toThrow(
      "Same-origin",
    );
    await api.detail("steam:570");
    expect(fetcher.mock.calls[0][0]).toBe("/api/v1/games/steam%3A570");
  });
});
