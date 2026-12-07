package com.youtopia.insights;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Literal word incidence in a bounded source sample, independent of model predictions. */
public final class ReviewLexical {
    private ReviewLexical() {}
    public record Term(String term, int reviewCount, double sharePercent,
                       Integer previousReviewCount, Double previousSharePercent, Boolean newInSample) {}
    public record Daily(String date, ReviewInsights.Window window, int reviewCount,
                        Integer termReviewCount, boolean completeDay) {}
    public record View(String state, long appId, int days, UUID snapshotId, String contextDigest,
                       Instant asOf, ReviewInsights.Window window, ReviewInsights.Window availableWindow,
                       String sourceCoverage, String method, String stopwordPolicy, boolean modelIndependent, int totalReviews,
                       int currentReviews, boolean currentWindowCovered, ReviewInsights.Window previousWindow,
                       boolean previousWindowCovered, Integer previousReviews, String comparisonState,
                       List<Term> terms, String selectedTerm, List<Daily> daily,
                       List<String> limitations, String message) {
        public View {
            terms = List.copyOf(terms);
            daily = List.copyOf(daily);
            limitations = List.copyOf(limitations);
        }
    }
}
