package com.youtopia.insights;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.youtopia.integration.IsolatedTestServices;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.SingleConnectionDataSource;
import static org.assertj.core.api.Assertions.assertThat;

/** The generated main/GPU schema and the real JDBC reader share one synthetic transaction. */
class JdbcReviewSnapshotIntegrationTest {
    private Connection connection;
    private JdbcTemplate jdbc;
    private JdbcReviewSnapshotRepository repository;
    private UUID snapshotId;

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
        // Keep all DDL and invented data inside this rollback-only test transaction.
        jdbc.execute(sql.substring("BEGIN;".length(), sql.length() - "COMMIT;".length()));
        seed();
        jdbc.execute("SET LOCAL ROLE ytp_test_data_ro");
        repository = new JdbcReviewSnapshotRepository(jdbc);
    }

    private void seed() throws Exception {
        snapshotId = UUID.randomUUID();
        ObjectNode node = ReviewInsightTestFixtures.countedSnapshot(snapshotId, 570);
        seedPublication(node);
    }

    private void seedPublication(ObjectNode node) throws Exception {
        UUID job = UUID.randomUUID();
        UUID publication = UUID.fromString(node.path("snapshotId").asText());
        long appId = node.path("game").path("appId").longValue();
        ((ObjectNode) node.path("window")).put("from", ReviewInsightTestFixtures.TO.minusSeconds(60L * 86400).toString());
        ((ObjectNode) node.path("source")).put("selection", "DATABASE_KOREAN_WINDOW").put("coverage", "COMPLETE_FOR_QUERY");
        ((ObjectNode) node.path("model")).put("id", "Qwen/Qwen3-4B-Instruct-2507+human-qlora")
            .put("decisionKind", "GENERATION_LABELS").putNull("threshold");
        jdbc.update("INSERT INTO youtopia_review.analysis_model(model_key,spec,granularity) VALUES(?,?::jsonb,'LEAF') ON CONFLICT DO NOTHING", "b".repeat(64), "{}");
        jdbc.update("INSERT INTO youtopia_review.analysis_job(job_id,model_key,state,prepared_at,window_from,window_to,review_count) VALUES(?,?,'IMPORTED',?,?,?,?)",
            job, "b".repeat(64), ts(ReviewInsightTestFixtures.TO), ts(ReviewInsightTestFixtures.TO.minusSeconds(60L * 86400)),
            ts(ReviewInsightTestFixtures.TO), node.path("reviews").size());
        int ordinal = 0;
        for (JsonNode row : node.path("reviews")) {
            String id = row.path("reviewId").textValue(), revision = checksum("revision:" + appId + ":" + id), observation = checksum("observation:" + appId + ":" + id);
            Instant created = Instant.parse(row.path("createdAt").textValue()), updated = Instant.parse(row.path("updatedAt").textValue());
            jdbc.update("INSERT INTO youtopia_review.review_identity VALUES(?,?,?,?,?)", appId, id, ts(created), ts(ReviewInsightTestFixtures.TO), ts(ReviewInsightTestFixtures.TO));
            jdbc.update("INSERT INTO youtopia_review.review_revision VALUES(?,?,?,?,?, 'korean',?,?,?,NULL)",
                appId, id, revision, row.path("text").textValue(), row.path("textSha256").textValue(), ts(created), ts(updated), row.path("votedUp").booleanValue());
            UUID batch = UUID.randomUUID();
            jdbc.update("INSERT INTO youtopia_review.collection_batch(batch_id,collection_id,manifest_sha256,as_of,manifest) VALUES(?,?,?,?,?::jsonb)",
                batch, UUID.randomUUID(), checksum("manifest:" + appId + ":" + id), ts(ReviewInsightTestFixtures.TO), "{}");
            jdbc.update("INSERT INTO youtopia_review.review_observation VALUES(?,?,?,?,?,?,?,NULL,?::jsonb)",
                observation, batch, appId, id, revision, ts(ReviewInsightTestFixtures.TO), ts(ReviewInsightTestFixtures.TO), "{}");
            jdbc.update("INSERT INTO youtopia_review.analysis_job_item VALUES(?,?,?,?,?,?)", job, ordinal++, appId, id, revision, observation);
        }
        String payload = ReviewInsightTestFixtures.JSON.writeValueAsString(node);
        jdbc.update("INSERT INTO youtopia_review.publication VALUES(?,?,?,?,?,?,'COMPLETE_FOR_QUERY')",
            publication, job, appId, ts(Instant.parse(node.path("generatedAt").textValue())), payload, checksum(payload));
        jdbc.update("INSERT INTO youtopia_review.current_publication VALUES(?,?)", appId, publication);
    }

    private static Timestamp ts(Instant value) { return Timestamp.from(value); }
    private static String checksum(String value) { return FileReviewSnapshotRepository.sha256(value.getBytes(StandardCharsets.UTF_8)); }

    @AfterEach void cleanup() throws Exception {
        if (connection != null) { connection.rollback(); connection.close(); }
    }

    @Test void generatedViewsExposeExactHashedJsonAndBindCurrentAndPinnedSnapshots() {
        assertThat(repository.games().state()).isEqualTo("READY");
        assertThat(repository.games().games()).singleElement().satisfies(game -> {
            assertThat(game.appId()).isEqualTo(570);
            assertThat(game.reviewCount()).isEqualTo(7);
            assertThat(game.genres()).hasSize(1);
        });
        var current = repository.select(570, null);
        assertThat(current.state()).isEqualTo("READY");
        assertThat(current.snapshot().threshold()).isNull();
        assertThat(current.snapshot().id()).isEqualTo(snapshotId);
        assertThat(repository.select(570, snapshotId).snapshot().sha256()).isEqualTo(current.snapshot().sha256());
        assertThat(repository.select(730, snapshotId).state()).isEqualTo("NO_DATA");
    }

    @Test void realDbSourceDatesCountFailedAndAbstainedWithoutCountingInferenceAsPublication() {
        var view = new ReviewInsightService(repository).view(570, 7, snapshotId);
        assertThat(view.state()).isEqualTo("READY");
        assertThat(view.counts().collected()).isEqualTo(6);
        assertThat(view.counts().failed()).isEqualTo(1);
        assertThat(view.counts().abstained()).isEqualTo(1);
        assertThat(view.parentAspects()).containsExactly(
            new ReviewInsights.ParentAspect("SOUND", "사운드", 1, 1, 1, 3),
            new ReviewInsights.ParentAspect("USABILITY", "조작·편의성", 0, 1, 0, 1));
        assertThat(view.recentActivity().timeBasis()).isEqualTo("REVIEW_CREATED_AT");
        assertThat(view.recentActivity().periods()).filteredOn(period -> period.days() == 7).singleElement().satisfies(period -> {
            assertThat(period.currentCount()).isEqualTo(6L);
            assertThat(period.previousCount()).isEqualTo(1L);
            assertThat(period.comparisonState()).isEqualTo("READY");
            assertThat(period.changeCount()).isEqualTo(5L);
        });
        assertThat(jdbc.queryForObject("SELECT count(*) FROM youtopia_review.v_published_review_row WHERE snapshot_id=?", Long.class, snapshotId)).isEqualTo(7L);
    }

    @Test void sourceOnlyPublicationsStayQueryableButDoNotAdvertiseCompletedAnalysis() throws Exception {
        jdbc.execute("RESET ROLE");
        UUID waitingId = UUID.randomUUID(), emptyId = UUID.randomUUID(), zeroId = UUID.randomUUID();
        ObjectNode waiting = ReviewInsightTestFixtures.snapshot(waitingId, 730);
        waiting.withArray("reviews").add(ReviewInsightTestFixtures.review("2401", "합성 실패", 1, "FAILED"))
            .add(ReviewInsightTestFixtures.review("2402", "합성 보류", 1, "ABSTAINED"));
        seedPublication(waiting);
        ObjectNode empty = ReviewInsightTestFixtures.snapshot(emptyId, 427520);
        empty.withArray("reviews").add(ReviewInsightTestFixtures.review("2403", "합성 분석 완료 빈 예측", 1, "NO_ASPECT_PREDICTED"));
        seedPublication(empty);
        seedPublication(ReviewInsightTestFixtures.snapshot(zeroId, 294100));
        jdbc.execute("SET LOCAL ROLE ytp_test_data_ro");
        var service = new ReviewInsightService(repository);
        assertThat(service.availableAppIds()).containsExactlyInAnyOrder(570L, 427520L);
        assertThat(repository.games().games()).extracting(ReviewInsights.AvailableGame::appId)
            .containsExactlyInAnyOrder(570L, 427520L);
        var sourceOnly = service.view(730, 7, waitingId);
        assertThat(sourceOnly.state()).isEqualTo("NOT_ANALYZED");
        assertThat(sourceOnly.counts().collected()).isEqualTo(2);
        assertThat(sourceOnly.parentAspects()).isEmpty();
        assertThat(service.view(427520, 7, emptyId).state()).isEqualTo("READY");
        assertThat(service.view(427520, 7, emptyId).parentAspects()).isEmpty();
        assertThat(service.view(294100, 7, zeroId).state()).isEqualTo("NO_DATA");
    }
}
