package com.youtopia.reviews.activity;

import com.youtopia.integration.IsolatedTestServices;
import com.youtopia.steam.service.CcuRequestBudget;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.HexFormat;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.SingleConnectionDataSource;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.mock;

/** Owned synthetic DB only: no analysis jobs, model results, original reviews or external requests. */
class ReviewActivityIntegrationTest {
    private static final Instant NOW = Instant.parse("2026-12-07T03:00:00Z");
    private static final long DAY = 86400L;
    private Connection connection;
    private JdbcTemplate jdbc;
    private ReviewActivityService service;

    @BeforeEach void prepare() throws Exception {
        connection = DriverManager.getConnection(IsolatedTestServices.url("youtopia_source_test"), "postgres", "");
        connection.setAutoCommit(false);
        jdbc = new JdbcTemplate(new SingleConnectionDataSource(connection, true));
        var process = new ProcessBuilder("python3", "-B", "-c",
            "import sys; sys.path.insert(0,'tools'); import review_db_pipeline as p; print(p.schema_sql('ytp_test_data_ro'))")
            .redirectErrorStream(true).start();
        String sql = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8).strip();
        assertThat(process.waitFor(20, TimeUnit.SECONDS)).isTrue();
        assertThat(process.exitValue()).as(sql).isZero();
        assertThat(sql).startsWith("BEGIN;").endsWith("COMMIT;");
        jdbc.execute(sql.substring("BEGIN;".length(), sql.length() - "COMMIT;".length()));
        seed();
        jdbc.execute("SET LOCAL ROLE ytp_test_data_ro");
        service = new ReviewActivityService(true, new ReviewActivityRepository(jdbc),
            Clock.fixed(NOW, ZoneOffset.UTC), mock(CcuRequestBudget.class));
    }

    private void seed() throws Exception {
        UUID batch = scope(730, NOW.minusSeconds(60 * DAY), NOW, "COMPLETE_FOR_QUERY");
        row(730, "101", NOW.minusSeconds(DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), batch);
        row(730, "102", NOW.minusSeconds(7 * DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), batch);
        row(730, "103", NOW.minusSeconds(7 * DAY + 1), NOW.minusSeconds(300), NOW.minusSeconds(1), batch);
        row(730, "104", NOW.minusSeconds(14 * DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), batch);
        row(730, "105", NOW, NOW, NOW, batch);
        row(730, "106", NOW.minusSeconds(90 * DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), batch);
        // Re-observing an already-known publication after the request cutoff cannot subtract it.
        row(730, "107", NOW.minusSeconds(2 * DAY), NOW.minusSeconds(600), NOW.plusSeconds(60), batch);
        // A review not known at the cutoff cannot leak in from a later collection.
        row(730, "108", NOW.minusSeconds(3 * DAY), NOW.plusSeconds(1), NOW.plusSeconds(2), batch);
        jdbc.update("INSERT INTO youtopia_review.review_observation VALUES(?,?,730,?,?,?,?,NULL,?::jsonb)",
            hash("repeat-observation"), batch, "101", hash("revision:730:101"), ts(NOW), ts(NOW), "{}");

        UUID other = scope(427520, NOW.minusSeconds(60 * DAY), NOW, "COMPLETE_FOR_QUERY");
        row(427520, "201", NOW.minusSeconds(8 * DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), other);
        UUID partial = scope(570, NOW.minusSeconds(60 * DAY), NOW, "PARTIAL");
        row(570, "301", NOW.minusSeconds(DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), partial);

        Instant old = Instant.parse("2026-09-15T00:00:00Z");
        UUID stale = scope(321, old.minusSeconds(60 * DAY), old, "COMPLETE_FOR_QUERY");
        row(321, "401", old.minusSeconds(DAY), old.minusSeconds(100), old.minusSeconds(1), stale);

        UUID fragmented = scope(334, NOW.minusSeconds(60 * DAY), NOW.minusSeconds(3 * DAY), "COMPLETE_FOR_QUERY");
        scope(334, NOW.minusSeconds(3 * DAY).plusSeconds(1), NOW, "COMPLETE_FOR_QUERY");
        row(334, "501", NOW.minusSeconds(DAY), NOW.minusSeconds(300), NOW.minusSeconds(1), fragmented);
    }

    private UUID scope(long appId, Instant from, Instant to, String coverage) throws Exception {
        UUID batch = UUID.randomUUID();
        jdbc.update("""
            INSERT INTO youtopia_review.collection_batch
              (batch_id,collection_id,manifest_sha256,as_of,manifest,imported_at)
            VALUES(?,?,?,?,?::jsonb,?)
            """, batch, UUID.randomUUID(), hash("manifest:" + batch), ts(to), "{}", ts(to));
        jdbc.update("INSERT INTO youtopia_review.collection_scope VALUES(?,?,?,?,?,'SYNTHETIC',true,false)",
            batch, appId, ts(from), ts(to), coverage);
        return batch;
    }

    private void row(long appId, String id, Instant created, Instant first, Instant last, UUID batch) throws Exception {
        String revision = hash("revision:" + appId + ":" + id), observation = hash("observation:" + appId + ":" + id);
        String text = "합성 리뷰량 검사 " + appId + ":" + id;
        jdbc.update("INSERT INTO youtopia_review.review_identity VALUES(?,?,?,?,?)", appId, id, ts(created), ts(first), ts(last));
        jdbc.update("INSERT INTO youtopia_review.review_revision VALUES(?,?,?,?,?,'korean',?,?,true,NULL)",
            appId, id, revision, text, hash(text), ts(created), ts(last));
        jdbc.update("INSERT INTO youtopia_review.review_observation VALUES(?,?,?,?,?,?,?,NULL,?::jsonb)",
            observation, batch, appId, id, revision, ts(last), ts(last), "{}");
        jdbc.update("INSERT INTO youtopia_review.review_current VALUES(?,?,?,?,?,?)", appId, id, revision,
            observation, ts(last), ts(last));
    }

    @AfterEach void cleanup() throws Exception {
        if (connection != null) { connection.rollback(); connection.close(); }
    }
    private static Timestamp ts(Instant value) { return Timestamp.from(value); }
    private static String hash(String value) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
    }

    @Test void genericGamesHaveSeparateRecentCountsBeforeAnyModelPublication() {
        var one = service.view(730, 7);
        assertThat(one.state()).isEqualTo("READY");
        var week = one.periods().getFirst();
        assertThat(week.currentObserved()).isEqualTo(3);
        assertThat(week.previousObserved()).isEqualTo(2);
        assertThat(week.changeCount()).isEqualTo(1);
        assertThat(week.changePercent()).isEqualTo(50.);
        assertThat(one.daily().stream().mapToLong(day -> day.count()).sum()).isEqualTo(3);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM youtopia_review.v_published_review_game", Long.class)).isZero();
        var other = service.view(427520, 7);
        assertThat(other.state()).isEqualTo("READY");
        assertThat(other.periods().getFirst().currentObserved()).isZero();
        assertThat(other.periods().getFirst().previousObserved()).isEqualTo(1);
        assertThat(other.periods().getFirst().changePercent()).isEqualTo(-100.);
    }

    @Test void repeatedObservationsRecentEditsAndFutureCollectionCannotChangePublicationDates() {
        var view = service.view(730, 30);
        assertThat(view.periods().getFirst().currentObserved()).isEqualTo(3);
        assertThat(view.periods().get(1).currentObserved()).isEqualTo(5);
        assertThat(view.periods().get(1).comparisonState()).isEqualTo("ZERO_BASELINE");
        assertThat(view.periods().get(1).changePercent()).isNull();
        assertThat(view.lastCollectedAt()).isEqualTo(NOW);
        // Last-seen-in-the-future row107 remains counted because it was first collected before NOW.
        assertThat(jdbc.queryForObject("SELECT count(*) FROM youtopia_review.v_review_current WHERE app_id=730 AND last_collected_at>?", Long.class, ts(NOW)))
            .isEqualTo(2);
    }

    @Test void unknownPartialAndCompleteZeroAreDifferentStates() {
        var unknown = service.view(999, 7);
        assertThat(unknown.state()).isEqualTo("NO_DATA");
        assertThat(unknown.periods().getFirst().currentObserved()).isNull();
        assertThat(unknown.daily()).allSatisfy(day -> assertThat(day.count()).isNull());
        var partial = service.view(570, 7);
        assertThat(partial.state()).isEqualTo("PARTIAL");
        assertThat(partial.periods().getFirst().currentObserved()).isEqualTo(1);
        assertThat(partial.periods().getFirst().changeCount()).isNull();
        var completeZero = service.view(427520, 7);
        assertThat(completeZero.periods().getFirst().currentObserved()).isZero();
        assertThat(completeZero.periods().getFirst().currentCoverage()).isEqualTo("COMPLETE_FOR_QUERY");
    }

    @Test void historicalCollectionsAndFragmentedScopesDoNotProveCurrentCompleteCoverage() {
        var stale = service.view(321, 7);
        assertThat(stale.state()).isEqualTo("NO_DATA");
        assertThat(stale.lastCollectedAt()).isBefore(NOW.minusSeconds(60 * DAY));
        assertThat(stale.periods().getFirst().currentWindow().to()).isEqualTo(NOW);
        assertThat(stale.periods().getFirst().currentObserved()).isNull();
        var fragmented = service.view(334, 7);
        assertThat(fragmented.state()).isEqualTo("PARTIAL");
        assertThat(fragmented.periods().getFirst().currentCoverage()).isEqualTo("PARTIAL");
        assertThat(fragmented.periods().getFirst().changePercent()).isNull();
    }

    @Test void dailyBucketsUseKoreanCalendarAndClipTheRollingPeriodEdges() {
        var view = service.view(730, 7);
        assertThat(view.daily()).hasSize(8);
        var first = view.daily().getFirst();
        var last = view.daily().getLast();
        assertThat(first.date()).isEqualTo("2026-11-30");
        assertThat(first.window().from()).isEqualTo(NOW.minusSeconds(7 * DAY));
        assertThat(first.count()).isEqualTo(1);
        assertThat(first.completeDay()).isFalse();
        assertThat(last.date()).isEqualTo("2026-12-07");
        assertThat(last.window().to()).isEqualTo(NOW);
        assertThat(last.count()).isZero();
        assertThat(last.completeDay()).isFalse();
    }
}
