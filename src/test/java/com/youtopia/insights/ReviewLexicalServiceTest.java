package com.youtopia.insights;

import static org.junit.jupiter.api.Assertions.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.TO;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import static org.mockito.Mockito.*;

class ReviewLexicalServiceTest {
    @Test void countsOneOccurrencePerReviewAcrossEveryModelStatusAndKeepsNegationLiteral() {
        var service = service(30, List.of(
            review("1", "음악 음악 아니다 게임 정말", 1, "ANALYZED"),
            review("2", "음악 조작", 2, "FAILED"),
            review("3", "조작", 3, "ABSTAINED"),
            review("4", "아니다", 4, "NO_ASPECT_PREDICTED"),
            review("5", "음악", 8, "FAILED")));
        var result = service.view(570, 7, null, "음악");
        assertEquals("READY", result.state());
        assertEquals(4, result.currentReviews());
        assertEquals(1, result.previousReviews());
        assertTrue(result.modelIndependent());
        assertEquals("PARTIAL", result.sourceCoverage());
        var music = term(result, "음악");
        assertEquals(2, music.reviewCount());
        assertEquals(50.0, music.sharePercent());
        assertEquals(1, music.previousReviewCount());
        assertEquals(100.0, music.previousSharePercent());
        assertFalse(music.newInSample());
        assertTrue(term(result, "조작").newInSample());
        assertEquals(2, term(result, "아니다").reviewCount());
        assertTrue(result.terms().stream().noneMatch(row -> row.term().equals("게임") || row.term().equals("정말")));
        assertEquals(2, result.daily().stream().mapToInt(ReviewLexical.Daily::termReviewCount).sum());
        assertEquals(4, result.daily().stream().mapToInt(ReviewLexical.Daily::reviewCount).sum());
    }

    @Test void latestRevisionIsUsedOnceWhileOriginalPublicationTimeAndHalfOpenBoundaryStayFixed() {
        var old = review("1", "이전단어", 8, "FAILED");
        var edited = new ReviewSnapshotRepository.Review("1", "수정단어", "a".repeat(64), old.createdAt(),
            TO.minusSeconds(10), false, null, null, "FAILED", List.of());
        var exactStart = review("2", "경계단어", 7, "FAILED");
        var excludedEnd = review("3", "종료단어", 0, "FAILED");
        var result = service(30, List.of(edited, old, exactStart, excludedEnd, exactStart)).view(570, 7, null, null);
        assertEquals(2, result.totalReviews());
        assertEquals(1, result.currentReviews());
        assertEquals(1, result.previousReviews());
        assertEquals(List.of("경계단어"), result.terms().stream().map(ReviewLexical.Term::term).toList());
        assertTrue(result.daily().stream().allMatch(row -> row.termReviewCount() == null));
        assertEquals(1, result.daily().stream().mapToInt(ReviewLexical.Daily::reviewCount).sum());
    }

    @Test void missingPreviousWindowIsUnknownRatherThanZeroOrNewAndShortCurrentScopeIsExplicit() {
        var result = service(3, List.of(review("1", "관측단어", 1, "FAILED"))).view(570, 7, null, null);
        assertFalse(result.currentWindowCovered());
        assertFalse(result.previousWindowCovered());
        assertEquals("BASELINE_UNAVAILABLE", result.comparisonState());
        assertNull(result.previousReviews());
        assertNull(result.terms().getFirst().previousReviewCount());
        assertNull(result.terms().getFirst().previousSharePercent());
        assertNull(result.terms().getFirst().newInSample());
        assertEquals(TO.minusSeconds(3 * 86400L), result.window().from());
    }

    @Test void emptyStoredBaselineHasZeroCountButCannotEstablishNewnessOrAPercentage() {
        var result = service(30, List.of(review("1", "관측단어", 1, "FAILED"))).view(570, 7, null, null);
        assertTrue(result.previousWindowCovered());
        assertEquals(0, result.previousReviews());
        assertEquals("EMPTY_BASELINE", result.comparisonState());
        assertEquals(0, result.terms().getFirst().previousReviewCount());
        assertNull(result.terms().getFirst().newInSample());
        assertNull(result.terms().getFirst().previousSharePercent());
    }

    @Test void normalizationCopiesTextAndDropsAddressesNumbersAndOversizedWords() {
        String text = "ＢＧＭ bgm 음악 음악 https://source.invalid/비밀 www.hidden.invalid 주소@메일.test 123 abc123 "
            + "긴".repeat(33) + " 아니다";
        var source = review("1", text, 1, "FAILED");
        var result = service(30, List.of(source)).view(570, 7, null, "ＢＧＭ");
        assertEquals("bgm", result.selectedTerm());
        assertEquals(List.of("bgm", "아니다", "음악"), result.terms().stream().map(ReviewLexical.Term::term).toList());
        assertEquals(text, source.text());
        assertEquals(1, term(result, "bgm").reviewCount());
        assertEquals(1, term(result, "음악").reviewCount());
    }

    @Test void sortAndTopThirtyAreDeterministicAndDoNotExposeSourceIdentitiesOrText() {
        String text = java.util.stream.IntStream.range(0, 40).mapToObj(i -> "단어" + (char) ('가' + i))
            .collect(java.util.stream.Collectors.joining(" "));
        var service = service(30, List.of(review("private-synthetic-id", text, 1, "FAILED")));
        var first = service.view(570, 7, null, null);
        var second = service.view(570, 7, first.snapshotId(), null);
        assertEquals(30, first.terms().size());
        assertEquals(first, second);
        assertTrue(first.terms().stream().allMatch(row -> row.reviewCount() == 1));
        assertFalse(first.toString().contains("private-synthetic-id"));
        assertFalse(first.toString().contains(text));
    }

    @Test void sourceAndNoDataStatesRemainDifferentFromAnAvailableEmptyWordList() {
        var noWords = service(30, List.of(review("1", "게임 123", 1, "FAILED"))).view(570, 7, null, null);
        assertEquals("READY", noWords.state());
        assertEquals(1, noWords.currentReviews());
        assertTrue(noWords.terms().isEmpty());
        var empty = service(30, List.of()).view(570, 7, null, null);
        assertEquals("NO_DATA", empty.state());
        var unavailable = new ReviewLexicalService(repository(new ReviewSnapshotRepository.Selection("SOURCE_ERROR", null, "원천 미제공")))
            .view(570, 7, null, null);
        assertEquals("SOURCE_ERROR", unavailable.state());
        assertNull(unavailable.window());
        assertEquals("UNAVAILABLE", unavailable.sourceCoverage());
    }

    @Test void invalidScopesAndLiteralQueriesFailBeforeSourceRead() {
        var service = new ReviewLexicalService(repository(null));
        assertThrows(IllegalArgumentException.class, () -> service.view(0, 7, null, null));
        assertThrows(IllegalArgumentException.class, () -> service.view(570, 8, null, null));
        for (String term : List.of(".*", "음악 조작", "음악\u0000", "게임", "123", "긴".repeat(33), ""))
            assertThrows(IllegalArgumentException.class, () -> service.view(570, 7, null, term));
    }

    @Test void vocabularyLimitFailsClosedInsteadOfReturningAnApparentlyCompleteTopList() {
        List<ReviewSnapshotRepository.Review> rows = new ArrayList<>();
        for (int batch = 0; batch < 51; batch++) {
            var words = new StringBuilder();
            for (int i = 0; i < 1000; i++) {
                int value = batch * 1000 + i;
                words.append("어절").append((char) ('가' + value / 1000)).append((char) ('가' + value % 1000)).append(' ');
            }
            rows.add(review("" + batch, words.toString(), 1, "FAILED"));
        }
        var result = service(30, rows).view(570, 7, null, null);
        assertEquals("LIMIT_EXCEEDED", result.state());
        assertTrue(result.terms().isEmpty());
        assertTrue(result.daily().isEmpty());
    }

    @Test void validRequestUsesSharedSourceBudgetOnceAndInvalidInputDoesNotConsumeIt() {
        var budget = mock(com.youtopia.steam.service.CcuRequestBudget.class);
        var repository = repository(new ReviewSnapshotRepository.Selection("SOURCE_UNAVAILABLE", null, "미제공"));
        var service = new ReviewLexicalService(repository, budget);
        assertThrows(IllegalArgumentException.class, () -> service.view(570, 7, null, ".*"));
        verifyNoInteractions(budget);
        service.view(570, 7, null, null);
        verify(budget, times(1)).acquire();
        doThrow(new com.youtopia.steam.service.CcuRequestBudget.BudgetExceededException(10)).when(budget).acquire();
        assertThrows(com.youtopia.steam.service.CcuRequestBudget.BudgetExceededException.class,
            () -> service.view(570, 7, null, null));
    }

    @Test void longAddressFreeWordIsDroppedWithoutUnboundedAddressMatching() {
        assertTimeout(java.time.Duration.ofSeconds(2), () -> {
            var result = service(30, List.of(review("1", "긴".repeat(50_000) + " 음악", 1, "FAILED")))
                .view(570, 7, null, null);
            assertEquals(List.of("음악"), result.terms().stream().map(ReviewLexical.Term::term).toList());
        });
    }

    private static ReviewLexical.Term term(ReviewLexical.View result, String term) {
        return result.terms().stream().filter(row -> row.term().equals(term)).findFirst().orElseThrow();
    }
    private static ReviewLexicalService service(int availableDays, List<ReviewSnapshotRepository.Review> reviews) {
        var snapshot = new ReviewSnapshotRepository.Snapshot(UUID.randomUUID(), "a".repeat(64), TO.plusSeconds(60), 570,
            "합성 테스트", List.of(), new ReviewInsights.Window(TO.minusSeconds(availableDays * 86400L), TO), TO,
            "DATABASE_KOREAN_WINDOW", "korean", "test", "v1", "v0.6", "b".repeat(64), 0.5,
            "EXPERIMENTAL", reviews, "PARTIAL");
        return new ReviewLexicalService(repository(new ReviewSnapshotRepository.Selection("READY", snapshot, "준비됨")));
    }
    private static ReviewSnapshotRepository repository(ReviewSnapshotRepository.Selection selection) {
        return new ReviewSnapshotRepository() {
            public ReviewInsights.GameList games() { throw new AssertionError("No catalog read"); }
            public Selection select(long appId, UUID snapshotId) {
                if (selection == null) throw new AssertionError("Invalid input reached repository");
                return selection;
            }
        };
    }
    private static ReviewSnapshotRepository.Review review(String id, String text, int days, String status) {
        Instant created = TO.minusSeconds(days * 86400L);
        return new ReviewSnapshotRepository.Review(id, text,
            FileReviewSnapshotRepository.sha256(text.getBytes(StandardCharsets.UTF_8)), created, created.plusSeconds(1),
            false, null, null, status, List.of());
    }
}
