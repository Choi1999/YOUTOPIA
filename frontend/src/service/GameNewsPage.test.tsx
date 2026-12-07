import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, serviceApi } from "./api";
import { GameNewsPanel } from "./GameNewsPage";
import { gameNewsApi, isSafeGameNewsUrl, loadGameNews, validateGameNews, type GameNewsView } from "./gameNewsApi";
import { ServiceSessionContext } from "./SessionProvider";

const cutoff = Date.parse("2026-12-07T02:00:00Z");
const DAY = 86400000;
const iso = (value: number) => new Date(value).toISOString();

/** Invented announcement content and dates. No live news, review text or provider calls. */
function fixture(appId = 570, days: 7 | 30 = 7): GameNewsView {
  return {
    state: "READY", appId, gameId: `steam:${appId}`, days, asOf: iso(cutoff),
    window: { from: iso(cutoff - days * DAY), to: iso(cutoff) }, sourceCoverage: "BOUNDED_FEED_SAMPLE",
    events: [{ id: "12345", title: "합성 테스트 공지", summary: "합성 공지의 일반 텍스트입니다.",
      url: `https://store.steampowered.com/news/app/${appId}/view/12345`,
      publishedAt: iso(cutoff - DAY), sourceFeed: "steam_community_announcements" }],
    method: { name: "STEAM_GET_NEWS_FOR_APP", feed: "steam_community_announcements", requestedCount: 100,
      maxPages: 3, pagesFetched: 1, returnedItems: 3, acceptedItems: 2, discardedItems: 1, stopReason: "SHORT_PAGE" },
    limitations: ["합성 제한 피드 표본입니다. 전체 공지 이력이 아닙니다."], message: "합성 공지 표본입니다.",
  };
}
function missing(state: "NOT_CONFIGURED" | "NO_SNAPSHOT" = "NO_SNAPSHOT"): GameNewsView {
  return { ...fixture(), state, asOf: null, window: null, sourceCoverage: null, events: null, method: null };
}
const session = { status: "guest" as const, identity: null, generation: 1,
  refresh: async () => {}, login: async () => {}, logout: async () => {} };
function panel(appId = 570, days: 7 | 30 = 7) {
  return <ServiceSessionContext.Provider value={session}><GameNewsPanel appId={appId} days={days} /></ServiceSessionContext.Provider>;
}
afterEach(() => vi.restoreAllMocks());

describe("stored official announcement response", () => {
  it("accepts only the three verified HTTPS announcement URL forms", () => {
    const urls = [
      "https://store.steampowered.com/news/app/570/view/12345",
      "https://steamcommunity.com/games/570/announcements/detail/12345/",
      "https://steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/12345",
    ];
    for (const url of urls) {
      const view = fixture(); view.events![0].url = url;
      expect(isSafeGameNewsUrl(url, 570)).toBe(true);
      expect(validateGameNews(view, 570, 7)).toBe(view);
    }
    for (const url of [
      "javascript:alert(1)", "http://store.steampowered.com/news/app/570/view/1",
      "https://store.steampowered.com.evil.invalid/news/app/570/view/1",
      "https://evil.invalid/news/app/570/view/1", "//store.steampowered.com/news/app/570/view/1",
      "https://user@store.steampowered.com/news/app/570/view/1",
      "https://store.steampowered.com:443/news/app/570/view/1",
      "https://store.steampowered.com/news/app/571/view/1",
      "https://store.steampowered.com/news/app/570/view/1?next=evil",
      "https://store.steampowered.com/news/app/570/view/1#fragment",
      "https://steamcommunity.com/games/570/announcements/detail/%31",
      "https://steamstore-a.akamaihd.net/news/externalpost/otherfeed/1",
      "https://store.steampowered.com/news/app/570/view/1\n",
    ]) {
      expect(isSafeGameNewsUrl(url, 570)).toBe(false);
      const view = fixture(); view.events![0].url = url;
      expect(() => validateGameNews(view, 570, 7)).toThrow(ApiError);
    }
  });

  it("binds game, publication times and exact duration including nanosecond precision", () => {
    const changes: ((value: GameNewsView) => void)[] = [
      view => { view.appId = 571; }, view => { view.gameId = "steam:571"; }, view => { view.days = 30; },
      view => { view.asOf = "2026-02-31T02:00:00Z"; },
      view => { view.asOf += "\n"; },
      view => { view.window!.to = iso(cutoff + 1); },
      view => { view.window!.from = iso(cutoff - 7 * DAY + 1); },
      view => { view.events![0].publishedAt = iso(cutoff); },
      view => { view.events![0].publishedAt = iso(cutoff - 7 * DAY - 1); },
      view => { view.events![0].publishedAt = "2026-11-31T00:00:00Z"; },
      view => { view.window!.from = "2026-11-30T02:00:00.000000001Z"; },
    ];
    for (const change of changes) { const view = fixture(); change(view); expect(() => validateGameNews(view, 570, 7)).toThrow(ApiError); }
    const precise = fixture();
    precise.asOf = precise.window!.to = "2026-12-07T02:00:00.000000001Z";
    precise.window!.from = "2026-11-30T02:00:00.000000001Z";
    expect(validateGameNews(precise, 570, 7)).toBe(precise);
    const boundary = fixture(); boundary.events![0].publishedAt = boundary.window!.from;
    expect(validateGameNews(boundary, 570, 7)).toBe(boundary);
  });

  it("checks item identity, feed, codepoint lengths, counters and state consistency", () => {
    const changes: ((value: GameNewsView) => void)[] = [
      view => { view.events![0].id = "18446744073709551616"; },
      view => { view.events![0].id = "1e10"; }, view => { view.events!.push({ ...view.events![0] }); },
      view => { view.events![0].id = "12345\n"; },
      view => { view.events![0].title = "😀".repeat(301); },
      view => { view.events![0].summary = "가".repeat(801); },
      view => { view.events![0].sourceFeed = "external_news" as never; },
      view => { view.method!.feed = "external_news" as never; },
      view => { view.method!.name = "REVIEW_INFERENCE" as never; },
      view => { view.method!.requestedCount = 101; }, view => { view.method!.maxPages = 4; },
      view => { view.method!.pagesFetched = 0; }, view => { view.method!.pagesFetched = 4; },
      view => { view.method!.returnedItems = 101; view.method!.discardedItems = 99; },
      view => { view.method!.acceptedItems = 0; view.method!.discardedItems = 3; },
      view => { view.method!.discardedItems = 0; },
      view => { view.method!.stopReason = "UNKNOWN" as never; },
      view => { view.state = "PARTIAL"; }, view => { view.state = "NO_EVENTS_IN_SAMPLE"; },
      view => { view.events = []; }, view => { view.sourceCoverage = null; },
    ];
    for (const change of changes) { const view = fixture(); change(view); expect(() => validateGameNews(view, 570, 7)).toThrow(ApiError); }
    const emoji = fixture(); emoji.events![0].title = "😀".repeat(300); emoji.events![0].summary = "😀".repeat(800);
    expect(validateGameNews(emoji, 570, 7)).toBe(emoji);
  });

  it("keeps missing publications null and empty samples qualified, including partial empty samples", () => {
    for (const state of ["NOT_CONFIGURED", "NO_SNAPSHOT"] as const) {
      const view = missing(state);
      expect(validateGameNews(view, 570, 7)).toBe(view);
      expect(() => validateGameNews({ ...view, events: [] }, 570, 7)).toThrow(ApiError);
    }
    const empty = fixture(); empty.events = []; empty.state = "NO_EVENTS_IN_SAMPLE";
    expect(validateGameNews(empty, 570, 7)).toBe(empty);
    empty.state = "PARTIAL"; empty.method!.stopReason = "REQUEST_FAILED";
    expect(validateGameNews(empty, 570, 7)).toBe(empty);
  });

  it("uses only the same-origin free endpoint and validates input before requesting", async () => {
    const request = vi.spyOn(serviceApi, "request").mockResolvedValue(fixture(427520, 30));
    const cancel = new AbortController();
    await loadGameNews(427520, 30, cancel.signal);
    expect(request).toHaveBeenCalledWith("/api/v1/games/steam%3A427520/events?days=30", { signal: cancel.signal });
    await expect(loadGameNews(0, 7)).rejects.toThrow(ApiError);
    await expect(loadGameNews(570, 8 as never)).rejects.toThrow(ApiError);
    expect(request).toHaveBeenCalledTimes(1);
  });
});

describe("official announcement panel", () => {
  it("renders publisher content as literal text with a bounded source link and visible collection date", async () => {
    const view = fixture();
    view.events![0].title = '<script>alert("합성")</script>';
    view.events![0].summary = '<img src=x onerror="alert(1)"> **합성 공지**';
    vi.spyOn(gameNewsApi, "view").mockResolvedValue(view);
    const { container } = render(panel());
    const link = await screen.findByRole("link", { name: /<script>/ });
    expect(link).toHaveAttribute("href", view.events![0].url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText(view.events![0].summary)).toBeVisible();
    expect(container.querySelector("script,img,strong")).toBeNull();
    expect(screen.getByText(/자료 수집 기준.*2026.*최근 7일/)).toBeVisible();
    expect(screen.getByText(/전체 공지·패치 이력이 아닙니다/)).toBeVisible();
    expect(screen.getByText(/원인인지는 판정하지 않습니다/)).toBeVisible();
    expect(screen.getByText(/Steam에 새 수집 요청을 보내지 않습니다/)).toBeInTheDocument();
  });

  it("separates a missing snapshot from an empty bounded sample and a partially collected sample", async () => {
    const request = vi.spyOn(gameNewsApi, "view").mockResolvedValue(missing());
    const rendered = render(panel());
    await screen.findByRole("status", { name: "게임 공지 미제공" });
    expect(screen.queryByText(/표본의 공지 0개/)).toBeNull();
    const empty = fixture(620, 30); empty.events = []; empty.state = "NO_EVENTS_IN_SAMPLE";
    request.mockResolvedValue(empty);
    rendered.rerender(panel(620, 30));
    await screen.findByText(/전체 공지가 0개라는 뜻은 아닙니다/);
    const partial = fixture(427520); partial.state = "PARTIAL"; partial.method!.stopReason = "REQUEST_FAILED";
    request.mockResolvedValue(partial);
    rendered.rerender(panel(427520));
    expect(await screen.findByText(/수집이 일부만 완료/)).toBeVisible();
    expect(screen.getByRole("link", { name: /합성 테스트 공지/ })).toBeVisible();
  });

  it("aborts an old game's period request and cannot display a late response", async () => {
    let resolve!: (value: GameNewsView) => void;
    const request = vi.spyOn(gameNewsApi, "view").mockImplementationOnce(() => new Promise(done => { resolve = done; }))
      .mockResolvedValue(fixture(427520, 30));
    const rendered = render(panel());
    await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const signal = request.mock.calls[0][2]!;
    rendered.rerender(panel(427520, 30));
    const link = await screen.findByRole("link", { name: /합성 테스트 공지/ });
    expect(signal.aborted).toBe(true);
    expect(link).toHaveAttribute("href", expect.stringContaining("/427520/"));
    const old = fixture(); old.events![0].title = "이전 게임의 늦은 응답";
    await act(async () => resolve(old));
    expect(screen.queryByText(/이전 게임의 늦은 응답/)).toBeNull();
    expect(request.mock.calls.at(-1)?.slice(0, 2)).toEqual([427520, 30]);
  });

  it("shows retryable source errors without fabricating announcement counts", async () => {
    const request = vi.spyOn(gameNewsApi, "view").mockRejectedValueOnce(new ApiError(503, "SOURCE_UNAVAILABLE"))
      .mockResolvedValue(fixture());
    render(panel());
    const error = await screen.findByRole("alert");
    expect(within(error).getByText("데이터를 불러오지 못했습니다.")).toBeVisible();
    expect(screen.queryByRole("link")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
    expect(await screen.findByRole("link", { name: /합성 테스트 공지/ })).toBeVisible();
    expect(request).toHaveBeenCalledTimes(2);
  });
});
