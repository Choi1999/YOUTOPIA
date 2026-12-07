package com.youtopia.reviews.activity;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.DataRetrievalFailureException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/** Only bounded aggregate SELECTs over the existing review-source views. */
@Repository
public class ReviewActivityRepository {
    public record RequestedWindow(String key, ReviewActivity.Window window) {}
    public record Bucket(String key, ReviewActivity.Window window, long observed, String coverage) {}
    public record Snapshot(List<Bucket> buckets, Instant lastCollectedAt) {
        public Snapshot { buckets = List.copyOf(buckets); }
    }
    private final JdbcTemplate jdbc;

    @Autowired
    public ReviewActivityRepository(@Qualifier("dataSource") DataSource source) {
        this(new JdbcTemplate(source));
    }
    ReviewActivityRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
        this.jdbc.setQueryTimeout(3);
        this.jdbc.setFetchSize(40);
    }

    public Snapshot read(long appId, Instant asOf, List<RequestedWindow> windows) {
        if (windows.isEmpty() || windows.size() > 36) throw new IllegalArgumentException("Invalid activity windows");
        var args = new ArrayList<Object>();
        var values = new ArrayList<String>();
        for (var requested : windows) {
            values.add("(?::text,?::timestamptz,?::timestamptz)");
            args.add(requested.key());
            args.add(Timestamp.from(requested.window().from()));
            args.add(Timestamp.from(requested.window().to()));
        }
        String sql = """
            WITH windows(kind,window_from,window_to) AS (VALUES %s), facts AS (
              SELECT w.*,
                (SELECT count(DISTINCT r.review_id) FROM youtopia_review.v_review_current r
                 WHERE r.app_id=? AND r.created_at>=w.window_from AND r.created_at<w.window_to
                   AND r.first_collected_at<=?) AS observed,
                EXISTS(SELECT 1 FROM youtopia_review.v_review_collection_scope s
                 WHERE s.app_id=? AND s.coverage='COMPLETE_FOR_QUERY'
                   AND s.window_from<=w.window_from AND s.window_to>=w.window_to
                   AND s.window_to<=s.as_of AND s.as_of<=? AND s.imported_at<=?) AS complete,
                EXISTS(SELECT 1 FROM youtopia_review.v_review_collection_scope s
                 WHERE s.app_id=? AND s.window_from<w.window_to AND s.window_to>w.window_from
                   AND s.as_of<=? AND s.imported_at<=?) AS overlapping
              FROM windows w)
            SELECT kind,window_from,window_to,observed,
              CASE WHEN complete THEN 'COMPLETE_FOR_QUERY'
                   WHEN overlapping OR observed>0 THEN 'PARTIAL' ELSE 'UNAVAILABLE' END AS coverage
            FROM facts
            """.formatted(String.join(",", values));
        Timestamp cutoff = Timestamp.from(asOf);
        args.addAll(List.of(appId, cutoff, appId, cutoff, cutoff, appId, cutoff, cutoff));
        List<Bucket> buckets = jdbc.query(sql, (r, index) -> new Bucket(r.getString("kind"),
            new ReviewActivity.Window(r.getTimestamp("window_from").toInstant(), r.getTimestamp("window_to").toInstant()),
            r.getLong("observed"), r.getString("coverage")), args.toArray());
        if (buckets.size() != windows.size()) throw new DataRetrievalFailureException("Incomplete activity aggregate");
        Timestamp last = jdbc.queryForObject("""
            SELECT max(last_collected_at) FROM youtopia_review.v_review_current
            WHERE app_id=? AND last_collected_at<=?
            """, Timestamp.class, appId, cutoff);
        return new Snapshot(buckets, last == null ? null : last.toInstant());
    }
}
