package com.youtopia.reviews.activity;

import com.youtopia.steam.service.CcuRequestBudget;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Set;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataRetrievalFailureException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.support.TransactionTemplate;
import static com.youtopia.reviews.activity.ReviewActivity.*;
import static com.youtopia.reviews.activity.ReviewActivityRepository.*;

@Service
public class ReviewActivityService {
    private static final long DAY = 86400L;
    private static final ZoneId ZONE = ZoneId.of("Asia/Seoul");
    private static final Set<String> COVERAGES = Set.of("COMPLETE_FOR_QUERY", "PARTIAL", "UNAVAILABLE");
    private static final List<String> LIMITATIONS = List.of(
        "게임별 한국어 리뷰의 최초 작성일(createdAt) 기준 고유 리뷰 수입니다. 수집·수정·모델 분석 시각은 신규 작성일이 아닙니다.",
        "모델 판독과 무관한 원천 집계입니다. 항목별 긍정·부정이나 게임 이용자 수를 나타내지 않습니다.",
        "완전 수집은 해당 게임·언어·조회 기간에 한합니다. 부분 수집 건수는 확보한 표본이며 Steam 전체 리뷰 수를 뜻하지 않습니다.",
        "두 기간의 완전 수집이 확인될 때만 증감을 제공합니다. 직전 기간 0건의 증감률과 미확보 기간의 건수는 미제공입니다.");
    private final boolean enabled;
    private final ReviewActivityRepository repository;
    private final Clock clock;
    private final CcuRequestBudget budget;
    private final PlatformTransactionManager transactions;

    @Autowired
    public ReviewActivityService(@Value("${youtopia.review-activity.enabled:false}") boolean enabled,
            ReviewActivityRepository repository, Clock clock, CcuRequestBudget budget,
            @Qualifier("transactionManager") PlatformTransactionManager transactions) {
        this.enabled = enabled;
        this.repository = repository;
        this.clock = clock;
        this.budget = budget;
        this.transactions = transactions;
    }
    /** Owned in-memory adapters only; production always supplies a read-only transaction manager. */
    ReviewActivityService(boolean enabled, ReviewActivityRepository repository, Clock clock, CcuRequestBudget budget) {
        this(enabled, repository, clock, budget, null);
    }

    public View view(long appId, int days) {
        if (appId < 1 || appId > 4_294_967_295L || days != 7 && days != 30)
            throw new IllegalArgumentException("Invalid review activity scope");
        // PostgreSQL timestamptz keeps microseconds; use the same precision in window identities.
        Instant asOf = clock.instant().truncatedTo(ChronoUnit.MICROS);
        if (!enabled) return unavailable("NOT_CONFIGURED", appId, days, asOf);
        budget.acquire();
        try {
            List<RequestedWindow> windows = windows(days, asOf);
            Snapshot snapshot;
            if (transactions == null) snapshot = repository.read(appId, asOf, windows);
            else {
                var tx = new TransactionTemplate(transactions);
                tx.setReadOnly(true);
                tx.setTimeout(3);
                tx.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
                snapshot = tx.execute(status -> repository.read(appId, asOf, windows));
            }
            return result(appId, days, asOf, windows, snapshot);
        } catch (DataAccessException | TransactionException error) {
            return unavailable(sourceState(error), appId, days, asOf);
        }
    }

    static List<RequestedWindow> windows(int days, Instant asOf) {
        var windows = new ArrayList<RequestedWindow>();
        for (int period : List.of(7, 30)) {
            Instant from = asOf.minusSeconds(period * DAY);
            windows.add(new RequestedWindow("current-" + period, new Window(from, asOf)));
            windows.add(new RequestedWindow("previous-" + period, new Window(from.minusSeconds(period * DAY), from)));
        }
        Instant from = asOf.minusSeconds(days * DAY);
        var date = from.atZone(ZONE).toLocalDate();
        while (date.atStartOfDay(ZONE).toInstant().isBefore(asOf)) {
            Instant dayStart = date.atStartOfDay(ZONE).toInstant();
            Instant dayEnd = date.plusDays(1).atStartOfDay(ZONE).toInstant();
            windows.add(new RequestedWindow("day-" + date, new Window(
                dayStart.isBefore(from) ? from : dayStart, dayEnd.isAfter(asOf) ? asOf : dayEnd)));
            date = date.plusDays(1);
        }
        return List.copyOf(windows);
    }

    private static View result(long appId, int days, Instant asOf, List<RequestedWindow> windows, Snapshot snapshot) {
        if (snapshot == null || snapshot.buckets().size() != windows.size()
                || snapshot.lastCollectedAt() != null && snapshot.lastCollectedAt().isAfter(asOf)) throw invalid();
        var buckets = new LinkedHashMap<String, Bucket>();
        for (var bucket : snapshot.buckets()) {
            if (bucket == null || bucket.observed() < 0 || !COVERAGES.contains(bucket.coverage())
                    || "UNAVAILABLE".equals(bucket.coverage()) && bucket.observed() != 0
                    || buckets.putIfAbsent(bucket.key(), bucket) != null) throw invalid();
        }
        for (var requested : windows) {
            Bucket bucket = buckets.get(requested.key());
            if (bucket == null || !bucket.window().equals(requested.window())) throw invalid();
        }
        var periods = new ArrayList<Period>();
        for (int period : List.of(7, 30)) {
            Bucket current = buckets.get("current-" + period), previous = buckets.get("previous-" + period);
            boolean comparable = complete(current) && complete(previous);
            String comparison = comparable ? previous.observed() == 0 ? "ZERO_BASELINE" : "READY"
                : "UNAVAILABLE".equals(current.coverage()) && "UNAVAILABLE".equals(previous.coverage())
                    ? "UNAVAILABLE" : "COVERAGE_INSUFFICIENT";
            Long change = comparable ? current.observed() - previous.observed() : null;
            Double percent = comparable && previous.observed() > 0 ? change * 100.0 / previous.observed() : null;
            periods.add(new Period(period, current.window(), previous.window(), observed(current), observed(previous),
                current.coverage(), previous.coverage(), comparison, change, percent));
        }
        var daily = new ArrayList<Daily>();
        for (var requested : windows) {
            if (!requested.key().startsWith("day-")) continue;
            Bucket bucket = buckets.get(requested.key());
            var date = bucket.window().from().atZone(ZONE).toLocalDate();
            boolean completeDay = bucket.window().from().equals(date.atStartOfDay(ZONE).toInstant())
                && bucket.window().to().equals(date.plusDays(1).atStartOfDay(ZONE).toInstant());
            daily.add(new Daily(date.toString(), bucket.window(), observed(bucket), bucket.coverage(), completeDay));
        }
        var selected = buckets.get("current-" + days);
        String state = complete(selected) ? "READY" : "PARTIAL".equals(selected.coverage()) ? "PARTIAL" : "NO_DATA";
        return new View(state, appId, days, asOf, snapshot.lastCollectedAt(), "REVIEW_CREATED_AT", ZONE.getId(),
            periods, daily, LIMITATIONS);
    }
    private static boolean complete(Bucket bucket) { return "COMPLETE_FOR_QUERY".equals(bucket.coverage()); }
    private static Long observed(Bucket bucket) { return "UNAVAILABLE".equals(bucket.coverage()) ? null : bucket.observed(); }
    private static DataRetrievalFailureException invalid() { return new DataRetrievalFailureException("Invalid review activity aggregate"); }

    private static String sourceState(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof SQLException sql) {
                if ("42501".equals(sql.getSQLState())) return "PERMISSION_UNCONFIRMED";
                if (sql.getSQLState() != null && Set.of("42P01", "3F000", "42703").contains(sql.getSQLState())) return "PENDING_CONTRACT";
            }
        }
        return "SOURCE_UNAVAILABLE";
    }
    private static View unavailable(String state, long appId, int days, Instant asOf) {
        return new View(state, appId, days, asOf, null, "REVIEW_CREATED_AT", ZONE.getId(), List.of(), List.of(), LIMITATIONS);
    }
}
