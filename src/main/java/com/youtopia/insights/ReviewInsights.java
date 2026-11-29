package com.youtopia.insights;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Server-owned review scope, counts and literal source excerpts. */
public final class ReviewInsights {
    private ReviewInsights() {}
    public record Genre(String id, String name) {}
    public record AvailableGame(long appId, String name, List<Genre> genres, UUID snapshotId,
                                Instant asOf, int reviewCount, String qualityStatus) {
        public AvailableGame { genres = List.copyOf(genres); }
    }
    public record GameList(String state, List<AvailableGame> games, List<Genre> genres, String message) {
        public GameList { games = List.copyOf(games); genres = List.copyOf(genres); }
    }
    public record Window(Instant from, Instant to) {}
    public record Counts(int collected, int analyzed, int labeled, int noAspectPredicted, int failed, int abstained) {}
    public record Aspect(String leafId, String label, String category, int positiveOnly, int negativeOnly,
                         int mixed, int uniqueReviews) {}
    public record Metric(String id, String label, long value, String unit, long denominator) {}
    public record Evidence(String id, String reviewId, String quote, int start, int end,
                           String textSha256, Instant createdAt, List<String> labels, String sourceUrl) {
        public Evidence { labels = List.copyOf(labels); }
    }
    public record View(String state, long appId, String gameName, UUID snapshotId, String contextDigest,
                       int days, Instant asOf, Window window, List<Genre> genres, String language,
                       String qualityStatus, String modelVersion, String taxonomyVersion, Counts counts,
                       List<Aspect> aspects, List<Metric> metrics, List<Evidence> evidence,
                       List<String> limitations, String message) {
        public View {
            genres = List.copyOf(genres); aspects = List.copyOf(aspects); metrics = List.copyOf(metrics);
            evidence = List.copyOf(evidence); limitations = List.copyOf(limitations);
        }
    }
}
