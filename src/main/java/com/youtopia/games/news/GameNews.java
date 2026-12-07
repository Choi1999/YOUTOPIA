package com.youtopia.games.news;

import java.time.Instant;
import java.util.List;

/** Stored official announcement samples, never a complete patch/change history. */
public final class GameNews {
    private GameNews() {}

    public record Window(Instant from, Instant to) {}

    public record Event(String id, String title, String url, Instant publishedAt,
                        String summary, String sourceFeed) {}

    public record Method(String name, String feed, int requestedCount, int maxPages,
                         int pagesFetched, int returnedItems, int acceptedItems,
                         int discardedItems, String stopReason) {}

    public record View(String state, long appId, String gameId, int days, Instant asOf,
                       Window window, String sourceCoverage, List<Event> events,
                       Method method, List<String> limitations, String message) {}
}
