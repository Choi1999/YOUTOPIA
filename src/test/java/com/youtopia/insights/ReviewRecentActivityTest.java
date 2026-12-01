package com.youtopia.insights;

import static org.assertj.core.api.Assertions.*;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;

/** Invented publication/edit times and text only; no production DB, model, API or review corpus. */
class ReviewRecentActivityTest {
    private static final Instant TO = Instant.parse("2026-11-30T00:00:00Z");
    private static final long DAY = 86400L;
    private static ReviewSnapshotRepository.Review review(String id, Instant created, Instant edited, String status) {
        String text = "합성 음악 리뷰 " + id + " " + edited;
        return new ReviewSnapshotRepository.Review(id, text,
            FileReviewSnapshotRepository.sha256(text.getBytes(StandardCharsets.UTF_8)), created, edited,
            true, null, null, status, status.equals("ANALYZED") ? List.of("SOUND.MUSIC_BGM::긍정") : List.of());
    }
    private static ReviewSnapshotRepository.Snapshot snapshot(Instant from, Instant to,
            List<ReviewSnapshotRepository.Review> rows) {
        return new ReviewSnapshotRepository.Snapshot(UUID.randomUUID(), "a".repeat(64), to.plusSeconds(2 * DAY),
            570, "합성 날짜 검사 게임", List.of(), new ReviewInsights.Window(from, to), to.plusSeconds(DAY),
            "PROVIDED_KOREAN_LIMITED", "korean", "synthetic-date-model", "b".repeat(64), "v0.6",
            FileReviewSnapshotRepository.LABEL_SCHEMA_SHA256, .5, "EXPERIMENTAL", rows);
    }
    private static ReviewInsightService service(ReviewSnapshotRepository.Snapshot snapshot) {
        return new ReviewInsightService(new ReviewSnapshotRepository() {
            public ReviewInsights.GameList games() { throw new UnsupportedOperationException(); }
            public Selection select(long appId, UUID id) { return new Selection("READY", snapshot, "합성 자료"); }
        });
    }
    private static ReviewSnapshotRepository.Snapshot complete(ReviewSnapshotRepository.Snapshot value) {
        return new ReviewSnapshotRepository.Snapshot(value.id(), value.sha256(), value.generatedAt(), value.appId(),
            value.gameName(), value.genres(), value.window(), value.collectedAt(), "DATABASE_KOREAN_WINDOW",
            value.language(), value.modelId(), value.modelVersion(), value.taxonomyVersion(), value.labelSchemaSha256(),
            value.threshold(), value.qualityStatus(), value.reviews(), "COMPLETE_FOR_QUERY");
    }
    private static ReviewInsights.ReviewPeriodActivity period(ReviewInsights.View view, int days) {
        return view.recentActivity().periods().stream().filter(p -> p.days() == days).findFirst().orElseThrow();
    }

    @Test void oldReviewCollectedAndEditedTodayIsNotNewAndAllProcessingStatusesCountAsPublications() {
        var old = review("1001", TO.minusSeconds(20 * DAY), TO.minusSeconds(1), "ANALYZED");
        var rows = List.of(old,
            review("1002", TO.minusSeconds(DAY), TO.minusSeconds(1), "ANALYZED"),
            review("1003", TO.minusSeconds(2 * DAY), TO.minusSeconds(1), "NO_ASPECT_PREDICTED"),
            review("1004", TO.minusSeconds(3 * DAY), TO.minusSeconds(1), "FAILED"),
            review("1005", TO.minusSeconds(4 * DAY), TO.minusSeconds(1), "ABSTAINED"));
        var view = service(snapshot(TO.minusSeconds(30 * DAY), TO, rows)).view(570, 7, null);
        assertThat(view.counts()).isEqualTo(new ReviewInsights.Counts(4, 2, 1, 1, 1, 1));
        assertThat(period(view, 7).currentCount()).isEqualTo(4);
        assertThat(period(view, 30).currentCount()).isEqualTo(5);
        assertThat(view.metrics()).contains(new ReviewInsights.Metric("reviews.published.currentWindow",
            "작성일 기준 선택 범위의 수집 리뷰", 4, "reviews", 4));
        assertThat(view.recentActivity().asOf()).isEqualTo(TO);
        assertThat(view.asOf()).isEqualTo(TO.plusSeconds(2 * DAY));
        assertThat(view.recentActivity().timeBasis()).isEqualTo("REVIEW_CREATED_AT");
        assertThat(view.recentActivity().daily().stream().mapToInt(ReviewInsights.ReviewDailyActivity::count).sum()).isEqualTo(4);
    }

    @Test void consecutivePeriodsHaveHalfOpenPublicationBoundariesAndNoPartialSourceGrowthClaim() {
        var rows = List.of(
            review("1101", TO.minusSeconds(7 * DAY), TO.minusSeconds(1), "ANALYZED"),
            review("1102", TO.minusSeconds(7 * DAY + 1), TO.minusSeconds(1), "FAILED"),
            review("1103", TO.minusSeconds(14 * DAY), TO.minusSeconds(1), "ABSTAINED"),
            review("1104", TO.minusSeconds(1), TO.minusSeconds(1), "NO_ASPECT_PREDICTED"),
            review("1105", TO, TO, "ANALYZED"));
        var view = service(snapshot(TO.minusSeconds(30 * DAY), TO, rows)).view(570, 7, null);
        var p = period(view, 7);
        assertThat(p.currentCount()).isEqualTo(2);
        assertThat(p.previousCount()).isEqualTo(2);
        assertThat(p.currentWindowCovered()).isTrue(); assertThat(p.previousWindowCovered()).isTrue();
        assertThat(p.comparisonState()).isEqualTo("PARTIAL_SOURCE");
        assertThat(p.changeCount()).isNull(); assertThat(p.changePercent()).isNull();
        assertThat(view.recentActivity().state()).isEqualTo("PARTIAL");
    }

    @Test void priorThirtyDaysMissingIsUnknownRatherThanZeroAndTemporalCoverageDoesNotProveCensus() {
        var view = service(snapshot(TO.minusSeconds(30 * DAY), TO, List.of())).view(570, 30, null);
        var p = period(view, 30);
        assertThat(p.currentCount()).isZero(); assertThat(p.currentWindowCovered()).isTrue();
        assertThat(p.previousCount()).isNull(); assertThat(p.previousWindowCovered()).isFalse();
        assertThat(p.comparisonState()).isEqualTo("PREVIOUS_WINDOW_UNAVAILABLE");
        assertThat(p.changeCount()).isNull(); assertThat(p.changePercent()).isNull();
        var wider = service(snapshot(TO.minusSeconds(60 * DAY), TO, List.of())).view(570, 30, null);
        assertThat(period(wider, 30).previousCount()).isZero();
        assertThat(period(wider, 30).comparisonState()).isEqualTo("PARTIAL_SOURCE");
        assertThat(period(wider, 30).changePercent()).isNull();
    }

    @Test void shortStoredRangeReportsObservedCountWithoutPretendingItCoversSevenDays() {
        var view = service(snapshot(TO.minusSeconds(3 * DAY), TO,
            List.of(review("1201", TO.minusSeconds(DAY), TO.minusSeconds(1), "FAILED")))).view(570, 7, null);
        var p = period(view, 7);
        assertThat(p.currentCount()).isEqualTo(1); assertThat(p.currentWindowCovered()).isFalse();
        assertThat(p.previousCount()).isNull(); assertThat(p.comparisonState()).isEqualTo("CURRENT_WINDOW_PARTIAL");
        assertThat(view.window().from()).isEqualTo(TO.minusSeconds(3 * DAY));
        assertThat(view.recentActivity().daily().stream().mapToInt(ReviewInsights.ReviewDailyActivity::count).sum()).isEqualTo(1);
    }

    @Test void dailyDatesAreKoreanCalendarDaysAndClipPartialFirstAndLastDays() {
        Instant to = Instant.parse("2026-11-30T15:00:00Z"), from = to.minusSeconds(DAY);
        var complete = service(snapshot(from, to, List.of(
            review("1301", from, from, "FAILED"), review("1302", to.minusSeconds(1), to.minusSeconds(1), "ABSTAINED"))))
            .view(570, 7, null);
        assertThat(complete.recentActivity().timezone()).isEqualTo("Asia/Seoul");
        assertThat(complete.recentActivity().daily()).containsExactly(new ReviewInsights.ReviewDailyActivity(
            "2026-11-30", new ReviewInsights.Window(from, to), 2, true));
        var partial = service(snapshot(TO.minusSeconds(30 * DAY), TO, List.of())).view(570, 7, null);
        var days = partial.recentActivity().daily();
        assertThat(days).hasSize(8);
        assertThat(days.getFirst().completeDay()).isFalse(); assertThat(days.getLast().completeDay()).isFalse();
        assertThat(days.subList(1, days.size() - 1)).allMatch(ReviewInsights.ReviewDailyActivity::completeDay);
        assertThat(days.getFirst().window().from()).isEqualTo(partial.window().from());
        assertThat(days.getLast().window().to()).isEqualTo(partial.window().to());
    }

    @Test void repeatedObservationAndNewerRevisionCountOnceAndLatestRevisionFeedsRetrieval() {
        Instant created = TO.minusSeconds(DAY);
        var old = review("1401", created, created, "ANALYZED");
        var newest = review("1401", created, TO.minusSeconds(1), "FAILED");
        var snap = snapshot(TO.minusSeconds(30 * DAY), TO, List.of(old, newest, newest));
        var service = service(snap); var view = service.view(570, 7, null);
        assertThat(view.counts()).isEqualTo(new ReviewInsights.Counts(1, 0, 0, 0, 1, 0));
        assertThat(period(view, 7).currentCount()).isEqualTo(1);
        var retrieved = service.retrieve(570, 7, null, "음악");
        assertThat(retrieved.evidence()).hasSize(1);
        assertThat(retrieved.evidence().getFirst().textSha256()).isEqualTo(newest.textSha256());
    }

    @Test void conflictingPublicationOrSameTimeRevisionIsNotSilentlyCounted() {
        var row = review("1501", TO.minusSeconds(DAY), TO.minusSeconds(1), "ANALYZED");
        var changedPublication = review("1501", TO.minusSeconds(2 * DAY), TO.minusSeconds(1), "FAILED");
        assertThatThrownBy(() -> service(snapshot(TO.minusSeconds(30 * DAY), TO, List.of(row, changedPublication)))
            .view(570, 7, null)).isInstanceOf(IllegalStateException.class);
        var changedStatus = review("1501", row.createdAt(), row.updatedAt(), "FAILED");
        assertThatThrownBy(() -> service(snapshot(TO.minusSeconds(30 * DAY), TO, List.of(row, changedStatus)))
            .view(570, 7, null)).isInstanceOf(IllegalStateException.class);
    }

    @Test void unavailableSourceHasUnknownActivityRatherThanAnInventedEmptyTimeSeries() {
        var service = new ReviewInsightService(new ReviewSnapshotRepository() {
            public ReviewInsights.GameList games() { throw new UnsupportedOperationException(); }
            public Selection select(long appId, UUID id) { return new Selection("NOT_CONFIGURED", null, "미설정"); }
        });
        var activity = service.view(570, 7, null).recentActivity();
        assertThat(activity.state()).isEqualTo("UNAVAILABLE"); assertThat(activity.asOf()).isNull();
        assertThat(activity.availableWindow()).isNull(); assertThat(activity.periods()).isEmpty(); assertThat(activity.daily()).isEmpty();
    }

    @Test void completeQuerySourceCanCompareTwoCoveredPeriodsWithoutClaimingTheWholeMarket() {
        var rows = List.of(
            review("1601", TO.minusSeconds(DAY), TO.minusSeconds(1), "ANALYZED"),
            review("1602", TO.minusSeconds(2 * DAY), TO.minusSeconds(1), "FAILED"),
            review("1603", TO.minusSeconds(3 * DAY), TO.minusSeconds(1), "ABSTAINED"),
            review("1604", TO.minusSeconds(8 * DAY), TO.minusSeconds(1), "NO_ASPECT_PREDICTED"));
        var original = snapshot(TO.minusSeconds(60 * DAY), TO, rows);
        var partial = service(original).view(570, 7, null);
        var view = service(complete(original)).view(570, 7, null);
        var p = period(view, 7);
        assertThat(p.currentCount()).isEqualTo(3); assertThat(p.previousCount()).isEqualTo(1);
        assertThat(p.comparisonState()).isEqualTo("READY");
        assertThat(p.changeCount()).isEqualTo(2); assertThat(p.changePercent()).isEqualTo(200.);
        assertThat(view.recentActivity().state()).isEqualTo("COMPLETE_FOR_QUERY");
        assertThat(view.limitations()).anyMatch(x -> x.contains("조회 조건") && x.contains("전체 시장"));
        assertThat(view.limitations()).noneMatch(x -> x.contains("수집 범위는 PARTIAL") || x.contains("변화율은 제공하지 않습니다"));
        assertThat(view.contextDigest()).isNotEqualTo(partial.contextDigest());
    }

    @Test void completeQueryZeroBaselineHasAbsoluteChangeAndUnknownPercentWhileZeroCurrentCanBeMinusHundredPercent() {
        var currentOnly = complete(snapshot(TO.minusSeconds(60 * DAY), TO,
            List.of(review("1701", TO.minusSeconds(DAY), TO.minusSeconds(1), "FAILED"))));
        var zeroBaseline = period(service(currentOnly).view(570, 7, null), 7);
        assertThat(zeroBaseline.previousCount()).isZero();
        assertThat(zeroBaseline.comparisonState()).isEqualTo("ZERO_BASELINE");
        assertThat(zeroBaseline.changeCount()).isEqualTo(1); assertThat(zeroBaseline.changePercent()).isNull();
        var previousOnly = complete(snapshot(TO.minusSeconds(60 * DAY), TO,
            List.of(review("1702", TO.minusSeconds(8 * DAY), TO.minusSeconds(1), "ABSTAINED"))));
        var view = service(previousOnly).view(570, 7, null); var zeroCurrent = period(view, 7);
        assertThat(view.state()).isEqualTo("NO_DATA");
        assertThat(zeroCurrent.currentCount()).isZero(); assertThat(zeroCurrent.changeCount()).isEqualTo(-1);
        assertThat(zeroCurrent.changePercent()).isEqualTo(-100.);
        var empty = period(service(complete(snapshot(TO.minusSeconds(60 * DAY), TO, List.of()))).view(570, 7, null), 7);
        assertThat(empty.comparisonState()).isEqualTo("ZERO_BASELINE");
        assertThat(empty.changeCount()).isZero(); assertThat(empty.changePercent()).isNull();
    }
}
