package com.youtopia.insights;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Read-only snapshots; callers never join a second current pointer into a request. */
public interface ReviewSnapshotRepository {
    record Review(String reviewId, String text, String textSha256, Instant createdAt, Instant updatedAt,
                  boolean votedUp, Long playtimeAtReviewMinutes, Long playtimeTotalMinutes,
                  String status, List<String> labels) {
        public Review { labels = List.copyOf(labels); }
        public boolean analyzed() { return status.equals("ANALYZED") || status.equals("NO_ASPECT_PREDICTED"); }
    }
    record Snapshot(UUID id, String sha256, Instant generatedAt, long appId, String gameName,
                    List<ReviewInsights.Genre> genres, ReviewInsights.Window window, Instant collectedAt,
                    String selection, String language, String modelId, String modelVersion,
                    String taxonomyVersion, String labelSchemaSha256, double threshold, String qualityStatus,
                    List<Review> reviews) {
        public Snapshot { genres = List.copyOf(genres); reviews = List.copyOf(reviews); }
    }
    record Selection(String state, Snapshot snapshot, String message) {}
    ReviewInsights.GameList games();
    Selection select(long appId, UUID snapshotId);
}
