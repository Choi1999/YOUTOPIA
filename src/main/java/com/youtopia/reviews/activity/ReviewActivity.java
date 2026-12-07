package com.youtopia.reviews.activity;

import java.time.Instant;
import java.util.List;

/** Source publication counts, independent of classifier output and paid generation. */
public final class ReviewActivity {
    private ReviewActivity() {}
    public record Window(Instant from, Instant to) {}
    public record Period(int days, Window currentWindow, Window previousWindow,
                         Long currentObserved, Long previousObserved,
                         String currentCoverage, String previousCoverage,
                         String comparisonState, Long changeCount, Double changePercent) {}
    public record Daily(String date, Window window, Long count, String coverage, boolean completeDay) {}
    public record View(String state, long appId, int days, Instant asOf, Instant lastCollectedAt,
                       String timeBasis, String timezone, List<Period> periods, List<Daily> daily,
                       List<String> limitations) {
        public View {
            periods = List.copyOf(periods);
            daily = List.copyOf(daily);
            limitations = List.copyOf(limitations);
        }
    }
}
