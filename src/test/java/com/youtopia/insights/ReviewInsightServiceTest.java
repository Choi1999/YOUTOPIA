package com.youtopia.insights;

import static org.assertj.core.api.Assertions.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.*;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.file.Path;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class ReviewInsightServiceTest {
    @TempDir Path directory;
    @Test void fullUniqueReviewCountsUseHalfOpenCreatedScopeAndDerivedMixedWithoutLosingLabels() throws Exception {
        UUID id = UUID.randomUUID(); publish(directory, countedSnapshot(id, 570)); current(directory, 570, id);
        var service = new ReviewInsightService(new FileReviewSnapshotRepository(directory));
        var view = service.view(570, 7, null);
        assertThat(view.counts()).isEqualTo(new ReviewInsights.Counts(6, 4, 3, 1, 1, 1));
        var music = view.aspects().stream().filter(a -> a.leafId().equals("SOUND.MUSIC_BGM")).findFirst().orElseThrow();
        assertThat(music.positiveOnly()).isEqualTo(1); assertThat(music.negativeOnly()).isEqualTo(1);
        assertThat(music.mixed()).isEqualTo(1); assertThat(music.uniqueReviews()).isEqualTo(3);
        assertThat(view.evidence()).anySatisfy(e -> assertThat(e.labels()).contains(MUSIC_POS, MUSIC_NEG));
        assertThat(view.metrics()).filteredOn(m -> m.id().equals("aspect.SOUND.MUSIC_BGM.mixed"))
            .containsExactly(new ReviewInsights.Metric("aspect.SOUND.MUSIC_BGM.mixed", "음악·BGM 복합", 1, "reviews", 4));
        assertThat(service.view(570, 30, id).counts().collected()).isEqualTo(7);
        assertThat(view.contextDigest()).isNotEqualTo(service.view(570, 30, id).contextDigest());
        assertThat(view.qualityStatus()).isEqualTo("EXPERIMENTAL");
        assertThat(view.limitations()).anyMatch(s -> s.contains("이용자층"));
        assertThat(view.limitations()).anyMatch(s -> s.contains("새로 수집"));
    }
    @Test void literalExcerptOffsetsUseUnicodeCodepointsAndStayBoundedWithoutInventedText() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        String body = "😀" + "가".repeat(900) + "음악" + "나".repeat(1000) + "<script>합성</script>";
        for (int i = 0; i < 8; i++) ((ArrayNode) root.path("reviews"))
            .add(review(Integer.toString(1200+i), body + i, 1, "ANALYZED", MUSIC_POS));
        publish(directory, root); var view = new ReviewInsightService(new FileReviewSnapshotRepository(directory)).view(570, 7, id);
        assertThat(view.evidence()).hasSize(6);
        for (var evidence : view.evidence()) {
            String source = root.path("reviews").get(Integer.parseInt(evidence.reviewId()) - 1200).path("text").textValue();
            assertThat(evidence.quote().codePointCount(0, evidence.quote().length())).isLessThanOrEqualTo(800);
            assertThat(evidence.end()-evidence.start()).isEqualTo(evidence.quote().codePointCount(0, evidence.quote().length()));
            assertThat(evidence.quote()).isEqualTo(source.substring(source.offsetByCodePoints(0, evidence.start()), source.offsetByCodePoints(0, evidence.end())));
            assertThat(evidence.sourceUrl()).isEqualTo("https://steamcommunity.com/app/570/reviews/");
        }
        assertThat(view.evidence().get(0).start()).isGreaterThan(0);
    }
    @Test void emptyPredictionsRemainAnalyzedButAllFailedAndEmptyScopeDoNotBecomeReady() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("1400", "합성 평가의 모델 빈 출력입니다.", 1, "NO_ASPECT_PREDICTED"));
        publish(directory, root); var service = new ReviewInsightService(new FileReviewSnapshotRepository(directory));
        var ready = service.view(570, 7, id); assertThat(ready.state()).isEqualTo("READY"); assertThat(ready.aspects()).isEmpty();
        UUID failed = UUID.randomUUID(); ObjectNode bad = snapshot(failed, 570);
        ((ArrayNode) bad.path("reviews")).add(review("1401", "합성 실패입니다.", 1, "FAILED")); publish(directory, bad);
        assertThat(service.view(570, 7, failed).state()).isEqualTo("NOT_ANALYZED");
        UUID old = UUID.randomUUID(); ObjectNode older = snapshot(old, 570);
        ((ArrayNode) older.path("reviews")).add(review("1402", "합성 과거 원문입니다.", 9, "ANALYZED", MUSIC_POS)); publish(directory, older);
        assertThat(service.view(570, 7, old).state()).isEqualTo("NO_DATA");
        assertThatThrownBy(() -> service.view(570, 14, old)).isInstanceOf(IllegalArgumentException.class);
    }
    @Test void publicAggregationPreservesAll73LeavesAnd146RawOutputsRatherThanTheChatInputCap() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        String[] labels = FileReviewSnapshotRepository.leaves().keySet().stream()
            .flatMap(leaf -> java.util.stream.Stream.of(leaf + "::긍정", leaf + "::부정")).toArray(String[]::new);
        ((ArrayNode) root.path("reviews")).add(review("1600", "합성 전체 출력 보존 검사입니다.", 1, "ANALYZED", labels));
        publish(directory, root);
        var view = new ReviewInsightService(new FileReviewSnapshotRepository(directory)).view(570, 7, id);
        assertThat(view.aspects()).hasSize(73).allSatisfy(aspect -> {
            assertThat(aspect.mixed()).isEqualTo(1); assertThat(aspect.uniqueReviews()).isEqualTo(1);
        });
        assertThat(view.metrics()).hasSize(301);
        assertThat(view.evidence().get(0).labels()).hasSize(146);
        assertThat(view.counts().labeled()).isEqualTo(1);
        assertThat(view.parentAspects()).hasSize(12).allSatisfy(parent -> {
            assertThat(parent.positiveOnly()).isZero(); assertThat(parent.negativeOnly()).isZero();
            assertThat(parent.mixed()).isEqualTo(1); assertThat(parent.uniqueReviews()).isEqualTo(1);
        });
    }

    @Test void parentAggregatesUnionPolaritiesPerReviewRatherThanAddingLeafCounts() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 730);
        ArrayNode rows = (ArrayNode) root.path("reviews");
        rows.add(review("2001", "합성 같은 상위 분야의 두 긍정", 1, "ANALYZED", MUSIC_POS, "SOUND.SFX::긍정"));
        rows.add(review("2002", "합성 다른 세부 항목의 상반 감성", 2, "ANALYZED", MUSIC_POS, "SOUND.SFX::부정"));
        rows.add(review("2003", "합성 같은 세부 항목의 양극 감성", 3, "ANALYZED", MUSIC_POS, MUSIC_NEG));
        rows.add(review("2004", "합성 같은 상위 분야의 두 부정", 4, "ANALYZED", MUSIC_NEG, "SOUND.SFX::부정"));
        rows.add(review("2005", "합성 서로 다른 두 상위 분야", 5, "ANALYZED", "STORY.UNSPECIFIED::긍정", "GAMEPLAY.COMBAT::부정"));
        rows.add(review("2006", "합성 빈 예측", 1, "NO_ASPECT_PREDICTED"));
        rows.add(review("2007", "합성 실패", 1, "FAILED"));
        rows.add(review("2008", "합성 보류", 1, "ABSTAINED"));
        rows.add(review("2009", "합성 직전 기간 평가", 8, "ANALYZED", MUSIC_POS));
        rows.add(review("2011", "합성 현재 기간 하한 평가", 7, "ANALYZED", MUSIC_POS));
        publish(directory, root);
        var service = new ReviewInsightService(new FileReviewSnapshotRepository(directory));
        var view = service.view(730, 7, id);
        assertThat(view.counts()).isEqualTo(new ReviewInsights.Counts(9, 7, 6, 1, 1, 1));
        assertThat(view.parentAspects()).containsExactly(
            new ReviewInsights.ParentAspect("SOUND", "사운드", 2, 1, 2, 5),
            new ReviewInsights.ParentAspect("GAMEPLAY", "게임성", 0, 1, 0, 1),
            new ReviewInsights.ParentAspect("STORY", "스토리", 1, 0, 0, 1));
        int soundLeafTotal = view.aspects().stream().filter(a -> a.leafId().startsWith("SOUND."))
            .mapToInt(ReviewInsights.Aspect::uniqueReviews).sum();
        assertThat(soundLeafTotal).isGreaterThan(view.parentAspects().getFirst().uniqueReviews());
        assertThat(service.view(730, 30, id).parentAspects()).contains(
            new ReviewInsights.ParentAspect("SOUND", "사운드", 3, 1, 2, 6));
        assertThat(view.metrics()).noneMatch(metric -> metric.id().startsWith("parent."));
    }

    @Test void parentAggregatesFollowThePinnedSnapshotAndNeverReuseTheCurrentSnapshotResult() throws Exception {
        UUID oldId = UUID.randomUUID(), newId = UUID.randomUUID();
        ObjectNode old = snapshot(oldId, 570), latest = snapshot(newId, 570);
        ((ArrayNode) old.path("reviews")).add(review("2101", "합성 과거 모델 예측", 1, "ANALYZED", MUSIC_POS));
        ((ArrayNode) latest.path("reviews")).add(review("2101", "합성 최신 모델 예측", 1, "ANALYZED", MUSIC_NEG));
        publish(directory, old); publish(directory, latest); current(directory, 570, newId);
        var service = new ReviewInsightService(new FileReviewSnapshotRepository(directory));
        assertThat(service.view(570, 7, oldId).parentAspects()).containsExactly(
            new ReviewInsights.ParentAspect("SOUND", "사운드", 1, 0, 0, 1));
        assertThat(service.view(570, 7, null).parentAspects()).containsExactly(
            new ReviewInsights.ParentAspect("SOUND", "사운드", 0, 1, 0, 1));
    }

    @Test void absentFailedAndEmptyPredictionScopesNeverCreateParentOpinions() throws Exception {
        var service = new ReviewInsightService(new FileReviewSnapshotRepository(directory));
        assertThat(service.view(570, 7, null).parentAspects()).isEmpty();
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2201", "합성 실패", 1, "FAILED"))
            .add(review("2202", "합성 보류", 1, "ABSTAINED"))
            .add(review("2203", "합성 빈 예측", 1, "NO_ASPECT_PREDICTED"));
        publish(directory, root);
        var view = service.view(570, 7, id);
        assertThat(view.state()).isEqualTo("READY");
        assertThat(view.parentAspects()).isEmpty();
        assertThat(view.aspects()).isEmpty();
    }

    @Test void repeatedObservationsAndOldRevisionsCountOnceInTheLatestParentPolarity() {
        String oldText = "합성 이전 수정본", newText = "합성 최신 수정본";
        var old = new ReviewSnapshotRepository.Review("2301", oldText, "a".repeat(64), TO.minusSeconds(86400),
            TO.minusSeconds(600), true, null, null, "ANALYZED", java.util.List.of(MUSIC_POS));
        var latest = new ReviewSnapshotRepository.Review("2301", newText, "b".repeat(64), old.createdAt(),
            TO.minusSeconds(1), true, null, null, "ANALYZED", java.util.List.of("SOUND.SFX::부정"));
        var snapshot = new ReviewSnapshotRepository.Snapshot(UUID.randomUUID(), "c".repeat(64), TO.plusSeconds(60),
            730, "합성 수정본 게임", java.util.List.of(), new ReviewInsights.Window(TO.minusSeconds(30L * 86400), TO),
            TO, "PROVIDED_KOREAN_LIMITED", "korean", "synthetic-model", "d".repeat(64), "v0.6",
            FileReviewSnapshotRepository.LABEL_SCHEMA_SHA256, .5, "EXPERIMENTAL", java.util.List.of(old, latest, latest));
        var repository = new ReviewSnapshotRepository() {
            public ReviewInsights.GameList games() { throw new UnsupportedOperationException(); }
            public Selection select(long appId, UUID id) { return new Selection("READY", snapshot, "합성"); }
        };
        var view = new ReviewInsightService(repository).view(730, 7, snapshot.id());
        assertThat(view.counts().collected()).isEqualTo(1);
        assertThat(view.parentAspects()).containsExactly(new ReviewInsights.ParentAspect("SOUND", "사운드", 0, 1, 0, 1));
        assertThat(view.aspects()).singleElement().satisfies(aspect -> assertThat(aspect.leafId()).isEqualTo("SOUND.SFX"));
    }
}
