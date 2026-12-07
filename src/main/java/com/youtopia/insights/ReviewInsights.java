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
    /** Per-review union of leaf polarities within a parent, never a sum of leaf counts. */
    public record ParentAspect(String parentId, String label, int positiveOnly, int negativeOnly,
                               int mixed, int uniqueReviews) {}
    public record Metric(String id, String label, long value, String unit, long denominator) {}
    /** Publication-time counts in the stored source population, never an inferred full-market total. */
    public record ReviewPeriodActivity(int days, Window currentWindow, Window previousWindow,
                                       Long currentCount, Long previousCount,
                                       boolean currentWindowCovered, boolean previousWindowCovered,
                                       String comparisonState, Long changeCount, Double changePercent) {}
    /** completeDay describes calendar-time coverage only; source completeness remains in RecentActivity.state. */
    public record ReviewDailyActivity(String date, Window window, int count, boolean completeDay) {}
    public record RecentActivity(String state, String timeBasis, String timezone, Instant asOf,
                                  Window availableWindow, List<ReviewPeriodActivity> periods,
                                  List<ReviewDailyActivity> daily, List<String> limitations) {
        public RecentActivity {
            periods = List.copyOf(periods); daily = List.copyOf(daily); limitations = List.copyOf(limitations);
        }
    }
    public record Evidence(String id, String reviewId, String quote, int start, int end,
                           String textSha256, Instant createdAt, List<String> labels, String sourceUrl) {
        public Evidence { labels = List.copyOf(labels); }
    }
    public record View(String state, long appId, String gameName, UUID snapshotId, String contextDigest,
                       int days, Instant asOf, Window window, List<Genre> genres, String language,
                       String qualityStatus, String modelVersion, String taxonomyVersion, Counts counts,
                       List<Aspect> aspects, List<Metric> metrics, List<Evidence> evidence,
                       List<String> limitations, String message, RecentActivity recentActivity,
                       List<ParentAspect> parentAspects) {
        public View {
            genres = List.copyOf(genres); aspects = List.copyOf(aspects); metrics = List.copyOf(metrics);
            evidence = List.copyOf(evidence); limitations = List.copyOf(limitations);
            parentAspects = List.copyOf(parentAspects);
        }
        /** Preserve source compatibility for callers that have not requested parent display aggregates. */
        public View(String state, long appId, String gameName, UUID snapshotId, String contextDigest,
                    int days, Instant asOf, Window window, List<Genre> genres, String language,
                    String qualityStatus, String modelVersion, String taxonomyVersion, Counts counts,
                    List<Aspect> aspects, List<Metric> metrics, List<Evidence> evidence,
                    List<String> limitations, String message, RecentActivity recentActivity) {
            this(state, appId, gameName, snapshotId, contextDigest, days, asOf, window, genres,
                language, qualityStatus, modelVersion, taxonomyVersion, counts, aspects, metrics,
                evidence, limitations, message, recentActivity, List.of());
        }
        /** Preserve source compatibility for callers that have not requested publication activity. */
        public View(String state, long appId, String gameName, UUID snapshotId, String contextDigest,
                    int days, Instant asOf, Window window, List<Genre> genres, String language,
                    String qualityStatus, String modelVersion, String taxonomyVersion, Counts counts,
                    List<Aspect> aspects, List<Metric> metrics, List<Evidence> evidence,
                    List<String> limitations, String message) {
            this(state, appId, gameName, snapshotId, contextDigest, days, asOf, window, genres,
                language, qualityStatus, modelVersion, taxonomyVersion, counts, aspects, metrics,
                evidence, limitations, message, null);
        }
    }
}
