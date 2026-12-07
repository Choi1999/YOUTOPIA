package com.youtopia.insights;

import static org.assertj.core.api.Assertions.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.*;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

/** Query-only stub; no connections, database credentials, network or production data. */
class JdbcReviewSnapshotRepositoryTest {
    private static final String GENRES = "[{\"id\":\"1\",\"name\":\"합성 공식 장르\"}]";

    private static final class QueryStub extends JdbcTemplate {
        List<?> rows = List.of(); RuntimeException failure; int calls;
        String sql; List<Object> arguments = List.of();
        @SuppressWarnings("unchecked")
        private <T> List<T> result(String statement, Object... values) {
            calls++; sql = statement; arguments = List.of(values);
            if (failure != null) throw failure;
            return (List<T>) rows;
        }
        @Override public <T> List<T> query(String sql, RowMapper<T> mapper) { return result(sql); }
        @Override public <T> List<T> query(String sql, RowMapper<T> mapper, Object... arguments) {
            return result(sql, arguments);
        }
    }
    private static JdbcReviewSnapshotRepository.DataRow data(ObjectNode node) throws Exception {
        String json = JSON.writeValueAsString(node); byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        return new JdbcReviewSnapshotRepository.DataRow(UUID.fromString(node.path("snapshotId").asText()),
            node.path("game").path("appId").longValue(), FileReviewSnapshotRepository.sha256(bytes), bytes.length, json);
    }
    private static JdbcReviewSnapshotRepository.CatalogRow catalog(long appId, UUID id, int count, long analyzed) {
        return new JdbcReviewSnapshotRepository.CatalogRow(appId, id, "합성 게임 " + appId, GENRES,
            TO, count, "EXPERIMENTAL", analyzed);
    }
    private static RuntimeException databaseFailure(String state) {
        return new DataAccessResourceFailureException("Synthetic database error",
            new IllegalStateException("Synthetic wrapper", new SQLException("Synthetic cause", state)));
    }

    @Test void currentAndPinnedSelectionsKeepTheRequestedIdentityAndUtf8ByteContract() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode node = DatabaseReviewSnapshotValidationTest.databaseSnapshot(id, 570);
        ((ObjectNode) node.path("source")).put("coverage", "COMPLETE_FOR_QUERY");
        var row = data(node); var jdbc = new QueryStub(); jdbc.rows = List.of(row);
        var repository = new JdbcReviewSnapshotRepository(jdbc);
        var current = repository.select(570, null);
        assertThat(current.state()).isEqualTo("READY"); assertThat(current.snapshot().id()).isEqualTo(id);
        assertThat(current.snapshot().coverage()).isEqualTo("COMPLETE_FOR_QUERY");
        assertThat(jdbc.arguments).containsExactly(570L);
        var pinned = repository.select(570, id);
        assertThat(pinned.snapshot().sha256()).isEqualTo(current.snapshot().sha256());
        assertThat(jdbc.arguments).containsExactly(570L, id);
        assertThat(jdbc.calls).isEqualTo(2);
        assertThat(row.bytes()).isGreaterThan(row.json().length());
        jdbc.rows = List.of(new JdbcReviewSnapshotRepository.DataRow(id, 570, row.sha256(), row.json().length(), row.json()));
        assertThat(repository.select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void noRowsAreUnknownDataAndInvalidAppIdsNeverReachTheDatabase() {
        var jdbc = new QueryStub(); var repository = new JdbcReviewSnapshotRepository(jdbc);
        var selected = repository.select(570, null);
        assertThat(selected.state()).isEqualTo("NO_DATA"); assertThat(selected.snapshot()).isNull();
        assertThat(selected.message()).contains("0건으로 표시하지 않습니다");
        assertThatThrownBy(() -> repository.select(0, null)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> repository.select(4_294_967_296L, null)).isInstanceOf(IllegalArgumentException.class);
        assertThat(jdbc.calls).isEqualTo(1);
    }

    @Test void multipleRowsAndUntrustedRowEnvelopeNeverReturnPartiallyValidatedContent() throws Exception {
        UUID id = UUID.randomUUID(); var row = data(DatabaseReviewSnapshotValidationTest.databaseSnapshot(id, 570));
        List<JdbcReviewSnapshotRepository.DataRow> invalid = List.of(
            new JdbcReviewSnapshotRepository.DataRow(null, 570, row.sha256(), row.bytes(), row.json()),
            new JdbcReviewSnapshotRepository.DataRow(id, 730, row.sha256(), row.bytes(), row.json()),
            new JdbcReviewSnapshotRepository.DataRow(UUID.randomUUID(), 570, row.sha256(), row.bytes(), row.json()),
            new JdbcReviewSnapshotRepository.DataRow(id, 570, row.sha256(), 0, row.json()),
            new JdbcReviewSnapshotRepository.DataRow(id, 570, row.sha256(), FileReviewSnapshotRepository.MAX_SNAPSHOT_BYTES + 1L, null),
            new JdbcReviewSnapshotRepository.DataRow(id, 570, row.sha256(), row.bytes(), null),
            new JdbcReviewSnapshotRepository.DataRow(id, 570, row.sha256(), row.bytes() - 1, row.json()),
            new JdbcReviewSnapshotRepository.DataRow(id, 570, "0".repeat(64), row.bytes(), row.json())
        );
        var jdbc = new QueryStub(); var repository = new JdbcReviewSnapshotRepository(jdbc);
        for (int i = 0; i < invalid.size(); i++) {
            jdbc.rows = List.of(invalid.get(i)); var selection = repository.select(570, id);
            assertThat(selection.state()).as("invalid row %s", i).isEqualTo("SNAPSHOT_INVALID");
            assertThat(selection.snapshot()).isNull();
        }
        jdbc.rows = List.of(row, row);
        assertThat(repository.select(570, null).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void databaseSqlStateFailuresRemainDifferentFromAnEmptySourceForBothReadPaths() {
        var jdbc = new QueryStub(); var repository = new JdbcReviewSnapshotRepository(jdbc);
        for (String state : List.of("42501", "42P01", "3F000", "42703", "08006")) {
            String expected = state.equals("42501") ? "PERMISSION_UNCONFIRMED"
                : state.equals("08006") ? "SOURCE_UNAVAILABLE" : "PENDING_CONTRACT";
            jdbc.failure = databaseFailure(state);
            assertThat(repository.select(570, null).state()).as(state).isEqualTo(expected);
            var games = repository.games(); assertThat(games.state()).as(state).isEqualTo(expected);
            assertThat(games.games()).isEmpty();
        }
        jdbc.failure = new QueryTimeoutException("Synthetic timeout");
        assertThat(repository.select(570, null).state()).isEqualTo("SOURCE_UNAVAILABLE");
        assertThat(repository.games().state()).isEqualTo("SOURCE_UNAVAILABLE");
        jdbc.failure = databaseFailure(null);
        assertThat(repository.select(570, null).state()).isEqualTo("SOURCE_UNAVAILABLE");
        assertThat(repository.games().state()).isEqualTo("SOURCE_UNAVAILABLE");
    }

    @Test void catalogListsOnlyCompletedAnalysisAndDoesNotAdvertiseSourceOnlyGamesAsAnalyzed() {
        UUID ready = UUID.randomUUID(), pending = UUID.randomUUID();
        var waiting = new JdbcReviewSnapshotRepository.CatalogRow(730, pending, "합성 대기 게임",
            "[{\"id\":\"2\",\"name\":\"대기 게임 장르\"}]", TO, 2, "EXPERIMENTAL", 0);
        var jdbc = new QueryStub(); jdbc.rows = List.of(catalog(570, ready, 3, 1), waiting);
        var repository = new JdbcReviewSnapshotRepository(jdbc); var games = repository.games();
        assertThat(games.state()).isEqualTo("READY");
        assertThat(games.games()).extracting(ReviewInsights.AvailableGame::snapshotId).containsExactly(ready);
        assertThat(games.games().getFirst().reviewCount()).isEqualTo(3);
        assertThat(games.genres()).containsExactly(new ReviewInsights.Genre("1", "합성 공식 장르"));
        assertThat(new ReviewInsightService(repository).availableAppIds()).containsExactly(570L);
        jdbc.rows = List.of(waiting);
        assertThat(repository.games().state()).isEqualTo("NOT_ANALYZED");
        assertThat(repository.games().games()).isEmpty();
        assertThat(new ReviewInsightService(repository).availableAppIds()).isEmpty();
        jdbc.rows = List.of(catalog(570, ready, 0, 0));
        assertThat(repository.games().state()).isEqualTo("NO_DATA");
        assertThat(repository.games().games()).isEmpty();
        jdbc.rows = List.of(); assertThat(repository.games().state()).isEqualTo("NO_DATA");
    }

    @Test void failedModelProcessingStillAllowsPublicationCountsAndRawTextRetrieval() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode node = DatabaseReviewSnapshotValidationTest.databaseSnapshot(id, 570);
        node.putArray("reviews").add(review("1901", "합성 음악 원문입니다.", 1, "FAILED"))
            .add(review("1902", "합성 음악 보류입니다.", 2, "ABSTAINED"));
        var jdbc = new QueryStub(); jdbc.rows = List.of(data(node));
        var service = new ReviewInsightService(new JdbcReviewSnapshotRepository(jdbc));
        var view = service.view(570, 7, null);
        assertThat(view.state()).isEqualTo("NOT_ANALYZED");
        assertThat(view.counts()).isEqualTo(new ReviewInsights.Counts(2, 0, 0, 0, 1, 1));
        assertThat(view.recentActivity().periods().getFirst().currentCount()).isEqualTo(2L);
        assertThat(service.retrieve(570, 7, id, "음악").evidence()).hasSize(2);
    }

    @Test void invalidCatalogMetadataFailsTheWholeResponseInsteadOfSilentlyShowingAValidPrefix() {
        UUID id = UUID.randomUUID(); var good = catalog(570, id, 2, 1);
        List<JdbcReviewSnapshotRepository.CatalogRow> bad = List.of(
            catalog(0, id, 2, 1), catalog(4_294_967_296L, id, 2, 1), catalog(730, null, 2, 1),
            catalog(730, id, -1, 0), catalog(730, id, FileReviewSnapshotRepository.MAX_REVIEWS + 1, 1),
            catalog(730, id, 2, -1), catalog(730, id, 2, 3),
            new JdbcReviewSnapshotRepository.CatalogRow(730, id, " ", GENRES, TO, 2, "EXPERIMENTAL", 1),
            new JdbcReviewSnapshotRepository.CatalogRow(730, id, "합성", GENRES, null, 2, "EXPERIMENTAL", 1),
            new JdbcReviewSnapshotRepository.CatalogRow(730, id, "합성", GENRES, TO, 2, "VALIDATED", 1)
        );
        var jdbc = new QueryStub(); var repository = new JdbcReviewSnapshotRepository(jdbc);
        for (int i = 0; i < bad.size(); i++) {
            jdbc.rows = List.of(good, bad.get(i)); var result = repository.games();
            assertThat(result.state()).as("invalid catalog row %s", i).isEqualTo("SNAPSHOT_INVALID");
            assertThat(result.games()).isEmpty();
        }
        jdbc.rows = List.of(good, good); assertThat(repository.games().state()).isEqualTo("SNAPSHOT_INVALID");
        var tooMany = new ArrayList<JdbcReviewSnapshotRepository.CatalogRow>();
        for (int i = 0; i <= FileReviewSnapshotRepository.MAX_INDEX_GAMES; i++) tooMany.add(catalog(i + 1, id, 1, 1));
        jdbc.rows = tooMany; assertThat(repository.games().state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void catalogGenreContractRejectsDuplicateIdsUnexpectedFieldsAndDuplicateJsonKeys() {
        var jdbc = new QueryStub(); var repository = new JdbcReviewSnapshotRepository(jdbc);
        for (String invalid : List.of("{}", "not-json", "[] {}", "[{\"id\":\"a\",\"name\":\"장르\"}]",
                "[{\"id\":\"1\",\"name\":\"장르\",\"extra\":true}]",
                "[{\"id\":\"1\",\"name\":\"장르\"},{\"id\":\"1\",\"name\":\"중복\"}]",
                "[{\"id\":\"1\",\"id\":\"2\",\"name\":\"장르\"}]")) {
            jdbc.rows = List.of(new JdbcReviewSnapshotRepository.CatalogRow(570, UUID.randomUUID(),
                "합성", invalid, TO, 1, "EXPERIMENTAL", 1));
            assertThat(repository.games().state()).as(invalid).isEqualTo("SNAPSHOT_INVALID");
        }
    }
}
