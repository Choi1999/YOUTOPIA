package com.youtopia.insights;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.DeserializationFeature;
import java.nio.charset.StandardCharsets;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/** Reads immutable, validated publications from the main database. Never writes or migrates. */
@Repository
@ConditionalOnProperty(name = "youtopia.insights.storage", havingValue = "jdbc")
public class JdbcReviewSnapshotRepository implements ReviewSnapshotRepository {
    static final String CATALOG_SQL = """
        SELECT g.app_id,g.snapshot_id,g.game_name,g.genres::text,g.generated_at,g.review_count,g.quality_status,
          (SELECT count(*) FROM youtopia_review.v_published_review_row r WHERE r.snapshot_id=g.snapshot_id
             AND r.status IN ('ANALYZED','NO_ASPECT_PREDICTED')) AS analyzed_count
        FROM youtopia_review.v_published_review_game g
        JOIN youtopia_review.v_current_review_snapshot c USING (app_id,snapshot_id)
        ORDER BY g.game_name,g.app_id LIMIT 1001
        """;
    static final String CURRENT_SQL = """
        SELECT snapshot_id,app_id,snapshot_sha256,octet_length(snapshot_json) AS snapshot_bytes,
          CASE WHEN octet_length(snapshot_json)<=33554432 THEN snapshot_json ELSE NULL END AS snapshot_json
        FROM youtopia_review.v_published_review_snapshot WHERE app_id=? AND is_current LIMIT 2
        """;
    static final String PINNED_SQL = """
        SELECT snapshot_id,app_id,snapshot_sha256,octet_length(snapshot_json) AS snapshot_bytes,
          CASE WHEN octet_length(snapshot_json)<=33554432 THEN snapshot_json ELSE NULL END AS snapshot_json
        FROM youtopia_review.v_published_review_snapshot WHERE app_id=? AND snapshot_id=? LIMIT 2
        """;
    private static final ObjectMapper JSON = new ObjectMapper(JsonFactory.builder()
        .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION).build())
        .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private final JdbcTemplate jdbc;

    @Autowired
    public JdbcReviewSnapshotRepository(@Qualifier("dataSource") DataSource dataSource) {
        this.jdbc = new JdbcTemplate(dataSource);
        this.jdbc.setQueryTimeout(3);
        this.jdbc.setFetchSize(100);
    }
    JdbcReviewSnapshotRepository(JdbcTemplate jdbc) { this.jdbc = jdbc; }
    record CatalogRow(long appId, UUID snapshotId, String name, String genres, Instant asOf,
                      int count, String quality, long analyzed) {}
    record DataRow(UUID id, long appId, String sha256, long bytes, String json) {}

    @Override public ReviewInsights.GameList games() {
        try {
            List<CatalogRow> rows = jdbc.query(CATALOG_SQL, (r, index) -> new CatalogRow(
                r.getLong("app_id"), r.getObject("snapshot_id", UUID.class), r.getString("game_name"),
                r.getString("genres"), instant(r.getTimestamp("generated_at")), r.getInt("review_count"),
                r.getString("quality_status"), r.getLong("analyzed_count")));
            if (rows.size() > FileReviewSnapshotRepository.MAX_INDEX_GAMES) throw new IllegalArgumentException();
            List<ReviewInsights.AvailableGame> games = new ArrayList<>();
            Set<Long> seen = new HashSet<>();
            boolean notAnalyzed = false;
            for (CatalogRow row : rows) {
                if (row.appId < 1 || row.appId > 4_294_967_295L || !seen.add(row.appId)
                        || row.snapshotId == null || row.name == null || row.name.isBlank() || row.name.length() > 240
                        || row.asOf == null || row.count < 0 || row.count > FileReviewSnapshotRepository.MAX_REVIEWS
                        || row.analyzed < 0 || row.analyzed > row.count || !"EXPERIMENTAL".equals(row.quality))
                    throw new IllegalArgumentException();
                List<ReviewInsights.Genre> genres = genres(row.genres);
                if (row.analyzed == 0) {
                    notAnalyzed |= row.count > 0;
                    continue;
                }
                games.add(new ReviewInsights.AvailableGame(row.appId,row.name,genres,row.snapshotId,row.asOf,row.count,row.quality));
            }
            List<ReviewInsights.Genre> genres = games.stream().flatMap(g -> g.genres().stream()).distinct()
                .sorted(java.util.Comparator.comparing(ReviewInsights.Genre::name).thenComparing(ReviewInsights.Genre::id)).toList();
            String state = !games.isEmpty() ? "READY" : notAnalyzed ? "NOT_ANALYZED" : "NO_DATA";
            return new ReviewInsights.GameList(state,games,genres,FileReviewSnapshotRepository.message(state));
        } catch (DataAccessException error) { return unavailableGames(databaseState(error)); }
        catch (RuntimeException error) { return unavailableGames("SNAPSHOT_INVALID"); }
    }

    @Override public Selection select(long appId, UUID snapshotId) {
        if (appId < 1 || appId > 4_294_967_295L) throw new IllegalArgumentException("Invalid app ID");
        try {
            var mapper = (org.springframework.jdbc.core.RowMapper<DataRow>) (r, index) -> new DataRow(
                r.getObject("snapshot_id", UUID.class),r.getLong("app_id"),r.getString("snapshot_sha256"),
                r.getLong("snapshot_bytes"),r.getString("snapshot_json"));
            List<DataRow> rows = snapshotId == null ? jdbc.query(CURRENT_SQL,mapper,appId)
                : jdbc.query(PINNED_SQL,mapper,appId,snapshotId);
            if (rows.isEmpty()) return unavailable("NO_DATA");
            if (rows.size() != 1) return unavailable("SNAPSHOT_INVALID");
            DataRow row = rows.getFirst();
            if (row.appId != appId || row.id == null || snapshotId != null && !snapshotId.equals(row.id)
                    || row.bytes < 1 || row.bytes > FileReviewSnapshotRepository.MAX_SNAPSHOT_BYTES || row.json == null)
                return unavailable("SNAPSHOT_INVALID");
            byte[] bytes = row.json.getBytes(StandardCharsets.UTF_8);
            if (bytes.length != row.bytes) return unavailable("SNAPSHOT_INVALID");
            Snapshot snapshot = FileReviewSnapshotRepository.databaseSnapshot(bytes,row.id,appId,row.sha256);
            return new Selection("READY",snapshot,"메인 DB의 검증된 리뷰 분석 자료입니다.");
        } catch (DataAccessException error) { return unavailable(databaseState(error)); }
        catch (RuntimeException error) { return unavailable("SNAPSHOT_INVALID"); }
    }

    private static Instant instant(Timestamp value) { return value == null ? null : value.toInstant(); }
    private static List<ReviewInsights.Genre> genres(String value) {
        if (value == null || value.length() > 16_384) throw new IllegalArgumentException();
        try {
            JsonNode rows = JSON.readTree(value);
            if (!rows.isArray() || rows.size() > 32) throw new IllegalArgumentException();
            var result = new ArrayList<ReviewInsights.Genre>(); var ids = new HashSet<String>();
            for (JsonNode row : rows) {
                if (!row.isObject() || row.size() != 2 || !row.path("id").isTextual() || !row.path("name").isTextual())
                    throw new IllegalArgumentException();
                String id = row.path("id").textValue(), name = row.path("name").textValue();
                if (!id.matches("[0-9]{1,64}") || !ids.add(id) || name.isBlank() || name.length() > 120)
                    throw new IllegalArgumentException();
                result.add(new ReviewInsights.Genre(id,name));
            }
            return List.copyOf(result);
        } catch (java.io.IOException error) { throw new IllegalArgumentException(); }
    }
    private static String databaseState(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof SQLException sql) {
                if ("42501".equals(sql.getSQLState())) return "PERMISSION_UNCONFIRMED";
                if (sql.getSQLState() != null && Set.of("42P01", "3F000", "42703").contains(sql.getSQLState())) return "PENDING_CONTRACT";
            }
        }
        return "SOURCE_UNAVAILABLE";
    }
    private static Selection unavailable(String state) {
        return new Selection(state,null,"리뷰 DB 조회 상태: " + state + ". 확인되지 않은 건수를 0건으로 표시하지 않습니다.");
    }
    private static ReviewInsights.GameList unavailableGames(String state) {
        return new ReviewInsights.GameList(state,List.of(),List.of(),unavailable(state).message());
    }
}
