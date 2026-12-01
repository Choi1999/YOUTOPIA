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
    }
}
