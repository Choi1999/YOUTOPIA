package com.youtopia.reviews.activity;

import com.youtopia.steam.service.CcuRequestBudget;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.function.Function;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static com.youtopia.reviews.activity.ReviewActivityRepository.*;

class ReviewActivityServiceTest {
    private static final Instant NOW = Instant.parse("2026-12-07T03:00:00.123456789Z");
    private final ReviewActivityRepository repository = mock(ReviewActivityRepository.class);
    private final CcuRequestBudget budget = mock(CcuRequestBudget.class);

    private ReviewActivityService service(boolean enabled) {
        return new ReviewActivityService(enabled, repository, Clock.fixed(NOW, ZoneOffset.UTC), budget);
    }
    private void buckets(Function<RequestedWindow, Bucket> factory) {
        when(repository.read(anyLong(), any(), anyList())).thenAnswer(call -> {
            List<RequestedWindow> windows = call.getArgument(2);
            return new Snapshot(windows.stream().map(factory).toList(), NOW.minusSeconds(10));
        });
    }
    private Bucket bucket(RequestedWindow window, long count, String coverage) {
        return new Bucket(window.key(), window.window(), count, coverage);
    }

    @Test void completeCurrentAndPreviousPeriodsExposeCountChangeWithoutModelOrSourceText() {
        buckets(w -> bucket(w, w.key().startsWith("previous-") ? 2
            : w.key().startsWith("day-") && !w.key().equals("day-2026-11-30") ? 0 : 3,
            "COMPLETE_FOR_QUERY"));
        var view = service(true).view(730, 7);
        assertThat(view.state()).isEqualTo("READY");
        assertThat(view.appId()).isEqualTo(730);
        assertThat(view.asOf()).isEqualTo(Instant.parse("2026-12-07T03:00:00.123456Z"));
        assertThat(view.periods()).hasSize(2).allSatisfy(period -> {
            assertThat(period.currentObserved()).isEqualTo(3);
            assertThat(period.previousObserved()).isEqualTo(2);
            assertThat(period.comparisonState()).isEqualTo("READY");
            assertThat(period.changeCount()).isEqualTo(1);
            assertThat(period.changePercent()).isEqualTo(50.);
        });
        assertThat(view.daily()).hasSize(8);
        assertThat(view.daily().getFirst().completeDay()).isFalse();
        assertThat(view.daily().getLast().completeDay()).isFalse();
        assertThat(view.daily().subList(1, 7)).allMatch(ReviewActivity.Daily::completeDay);
        assertThat(view.timeBasis()).isEqualTo("REVIEW_CREATED_AT");
        assertThat(view.timezone()).isEqualTo("Asia/Seoul");
        verify(budget).acquire();
        verify(repository).read(eq(730L), eq(view.asOf()), anyList());
    }

    @Test void uncoveredSourceIsUnknownWhileACompleteZeroRemainsAnActualZero() {
        buckets(w -> bucket(w, 0, "UNAVAILABLE"));
        var missing = service(true).view(427520, 30);
        assertThat(missing.state()).isEqualTo("NO_DATA");
        assertThat(missing.periods()).allSatisfy(period -> {
            assertThat(period.currentObserved()).isNull();
            assertThat(period.previousObserved()).isNull();
            assertThat(period.changeCount()).isNull();
        });
        assertThat(missing.daily()).allSatisfy(day -> assertThat(day.count()).isNull());
        buckets(w -> bucket(w, 0, "COMPLETE_FOR_QUERY"));
        var zero = service(true).view(427520, 30);
        assertThat(zero.state()).isEqualTo("READY");
        assertThat(zero.periods()).allSatisfy(period -> {
            assertThat(period.currentObserved()).isZero();
            assertThat(period.comparisonState()).isEqualTo("ZERO_BASELINE");
            assertThat(period.changeCount()).isZero();
            assertThat(period.changePercent()).isNull();
        });
        assertThat(zero.daily()).allSatisfy(day -> assertThat(day.count()).isZero());
    }

    @Test void partialSourceCannotProduceGrowthEvenWhenItHasMoreObservedRows() {
        buckets(w -> bucket(w, w.key().startsWith("previous-") ? 1
            : w.key().startsWith("day-") && !w.key().equals("day-2026-11-30") ? 0 : 20, "PARTIAL"));
        var view = service(true).view(570, 7);
        assertThat(view.state()).isEqualTo("PARTIAL");
        assertThat(view.periods()).allSatisfy(period -> {
            assertThat(period.currentObserved()).isEqualTo(20);
            assertThat(period.previousObserved()).isEqualTo(1);
            assertThat(period.comparisonState()).isEqualTo("COVERAGE_INSUFFICIENT");
            assertThat(period.changeCount()).isNull();
            assertThat(period.changePercent()).isNull();
        });
    }

    @Test void oldCollectionMetadataNeverMovesTheCurrentWindowToTheHistoricalCutoff() {
        when(repository.read(anyLong(), any(), anyList())).thenAnswer(call -> {
            List<RequestedWindow> windows = call.getArgument(2);
            return new Snapshot(windows.stream().map(w -> bucket(w, 0, "UNAVAILABLE")).toList(),
                Instant.parse("2026-09-15T00:00:00Z"));
        });
        var view = service(true).view(730, 7);
        assertThat(view.state()).isEqualTo("NO_DATA");
        assertThat(view.lastCollectedAt()).isEqualTo(Instant.parse("2026-09-15T00:00:00Z"));
        assertThat(view.periods().getFirst().currentWindow().to()).isEqualTo(view.asOf());
        assertThat(view.periods().getFirst().currentObserved()).isNull();
    }

    @Test void featureOffDoesNotReadDataOrConsumeTheReadBudget() {
        var view = service(false).view(730, 7);
        assertThat(view.state()).isEqualTo("NOT_CONFIGURED");
        assertThat(view.asOf()).isNotNull();
        assertThat(view.periods()).isEmpty();
        assertThat(view.daily()).isEmpty();
        verifyNoInteractions(repository, budget);
    }

    @Test void missingSchemaDeniedPrivilegeAndTransientFailuresHaveSeparateExplicitStates() {
        for (var state : List.of("42P01", "42501", "08006")) {
            doThrow(new DataAccessResourceFailureException("synthetic source failure", new SQLException("synthetic", state)))
                .when(repository).read(anyLong(), any(), anyList());
            String expected = switch (state) {
                case "42P01" -> "PENDING_CONTRACT";
                case "42501" -> "PERMISSION_UNCONFIRMED";
                default -> "SOURCE_UNAVAILABLE";
            };
            var view = service(true).view(730, 7);
            assertThat(view.state()).isEqualTo(expected);
            assertThat(view.periods()).isEmpty();
            assertThat(view.daily()).isEmpty();
        }
    }

    @Test void invalidAppOrUnsupportedPeriodCannotReachTheRepository() {
        assertThatThrownBy(() -> service(true).view(0, 7)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> service(true).view(730, 14)).isInstanceOf(IllegalArgumentException.class);
        verifyNoInteractions(repository, budget);
    }
}
