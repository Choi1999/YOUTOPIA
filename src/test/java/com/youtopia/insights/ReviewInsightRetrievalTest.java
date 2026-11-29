package com.youtopia.insights;

import static org.assertj.core.api.Assertions.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.*;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.file.Path;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class ReviewInsightRetrievalTest {
    @TempDir Path directory;
    private ReviewInsightService service() { return new ReviewInsightService(new FileReviewSnapshotRepository(directory)); }

    @Test void rareUnlabeledTopicUsesItsActualLongSourceAndCodepointOffsetsAfterNormalizationExpansion() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode snapshot = snapshot(id, 570);
        String body = "😀" + "ﬃ".repeat(950) + " 낚시의 손맛을 다룬 합성 원문입니다. " + "가".repeat(900);
        ((ArrayNode) snapshot.path("reviews")).add(review("2001", body, 1, "NO_ASPECT_PREDICTED"));
        ((ArrayNode) snapshot.path("reviews")).add(review("2002", "음악을 이야기한 별도 합성 원문입니다.", 1, "ANALYZED", MUSIC_POS));
        publish(directory, snapshot); current(directory, 570, id);
        var retrieved = service().retrieve(570, 7, id, "낚시에 대한 평가는 어떤가요?");
        assertThat(retrieved.state()).isEqualTo("READY"); assertThat(retrieved.mode()).isEqualTo("QUESTION_LEXICAL");
        assertThat(retrieved.evidence()).hasSize(1); var quote = retrieved.evidence().getFirst();
        assertThat(quote.reviewId()).isEqualTo("2001"); assertThat(quote.labels()).isEmpty();
        assertThat(quote.quote()).contains("낚시"); assertThat(quote.start()).isGreaterThan(0);
        assertThat(quote.end() - quote.start()).isEqualTo(800);
        assertThat(quote.quote()).isEqualTo(body.substring(body.offsetByCodePoints(0, quote.start()), body.offsetByCodePoints(0, quote.end())));
        assertThat(quote.textSha256()).isEqualTo(snapshot.path("reviews").get(0).path("textSha256").textValue());
    }

    @Test void questionAliasesFindSourcesEvenWhenAllModelStatusesAreFailedAbstainedOrEmpty() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2101", "합성 원문: 브금이 중간에 끊겨요.", 1, "FAILED"));
        ((ArrayNode) root.path("reviews")).add(review("2102", "합성 원문: OST를 별도로 듣고 있어요.", 2, "ABSTAINED"));
        ((ArrayNode) root.path("reviews")).add(review("2103", "합성 원문: 배경음은 작게 설정했어요.", 3, "NO_ASPECT_PREDICTED"));
        publish(directory, root);
        var found = service().retrieve(570, 7, id, "음악에 대해 알려주세요");
        assertThat(found.state()).isEqualTo("READY");
        assertThat(found.evidence()).extracting(ReviewInsights.Evidence::reviewId).containsExactlyInAnyOrder("2101", "2102", "2103");
        assertThat(found.evidence()).allSatisfy(e -> assertThat(e.labels()).isEmpty());
        assertThat(found.limitations()).anyMatch(s -> s.contains("실패·보류"));
    }

    @Test void unrelatedFalsePositiveModelLabelsCannotAdmitAReviewOrOverrideNoMatch() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2201", "합성 원문: 화면의 글자가 작아서 창을 확대했어요.", 1, "ANALYZED", "STORY.UNSPECIFIED::긍정"));
        publish(directory, root);
        var missed = service().retrieve(570, 7, id, "스토리에 대한 평가를 알려주세요");
        assertThat(missed.state()).isEqualTo("NO_RELEVANT_EVIDENCE"); assertThat(missed.evidence()).isEmpty();
        assertThat(missed.limitations()).anyMatch(s -> s.contains("실제로 없다는 뜻은 아닙니다"));
        assertThat(service().retrieve(570, 7, id, "요약해 주세요").state()).isEqualTo("NO_RELEVANT_EVIDENCE");
    }

    @Test void representativeModeUsesRecordedMetadataAndIncludesFailedSourcesWithoutInventingStatistics() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        for (int i = 0; i < 10; i++) ((ArrayNode) root.path("reviews"))
            .add(review(Integer.toString(2300 + i), "대표 선택을 위한 합성 원문 " + i, 1 + i, "FAILED"));
        publish(directory, root); current(directory, 570, id);
        assertThat(service().view(570, 30, id).state()).isEqualTo("NOT_ANALYZED");
        var found = service().retrieve(570, 30, id, "   ");
        assertThat(found.state()).isEqualTo("READY"); assertThat(found.mode()).isEqualTo("REPRESENTATIVE_SAMPLE");
        assertThat(found.evidence()).hasSize(6).extracting(ReviewInsights.Evidence::reviewId)
            .containsExactly("2300", "2301", "2302", "2303", "2304", "2305");
        assertThat(found.limitations()).anyMatch(s -> s.contains("통계적 대표성"));
    }

    @Test void fixedGameSnapshotAndHalfOpenPeriodAreRespectedDuringQuestionSearch() throws Exception {
        UUID id = UUID.randomUUID(), other = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2401", "합성 낚시 경계 원문입니다.", 7, "FAILED"));
        ((ArrayNode) root.path("reviews")).add(review("2402", "합성 낚시 과거 원문입니다.", 8, "FAILED"));
        publish(directory, root);
        ObjectNode next = snapshot(other, 730); ((ArrayNode) next.path("reviews"))
            .add(review("2403", "다른 게임의 합성 낚시 원문입니다.", 1, "FAILED")); publish(directory, next);
        current(directory, 570, id);
        assertThat(service().retrieve(570, 7, id, "낚시").evidence()).extracting(ReviewInsights.Evidence::reviewId).containsExactly("2401");
        assertThat(service().retrieve(570, 30, id, "낚시").evidence()).extracting(ReviewInsights.Evidence::reviewId).containsExactly("2401", "2402");
        current(directory, 570, other);
        assertThat(service().retrieve(570, 7, id, "낚시").evidence()).extracting(ReviewInsights.Evidence::reviewId).containsExactly("2401");
        assertThat(service().retrieve(570, 7, other, "낚시").state()).isEqualTo("SNAPSHOT_INVALID");
        assertThatThrownBy(() -> service().retrieve(570, 14, id, "낚시")).isInstanceOf(IllegalArgumentException.class);
    }

    @Test void genericWordSubstringsDoNotPretendCheatsOrModificationsExist() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2501", "핵심은 디렉터의 모델 설명이라는 합성 원문입니다. model", 1, "FAILED"));
        publish(directory, root);
        assertThat(service().retrieve(570, 7, id, "핵").state()).isEqualTo("NO_RELEVANT_EVIDENCE");
        assertThat(service().retrieve(570, 7, id, "렉").state()).isEqualTo("NO_RELEVANT_EVIDENCE");
        assertThat(service().retrieve(570, 7, id, "mod").state()).isEqualTo("NO_RELEVANT_EVIDENCE");
    }

    @Test void queryBoundsRejectInvalidUnicodeWhileEvidenceLabelsRemainDisplayOnly() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2601", "합성 원문은 컨트롤러 진동을 언급합니다.", 1, "ANALYZED", "STORY.UNSPECIFIED::부정"));
        publish(directory, root);
        var found = service().retrieve(570, 7, id, "패드의 햅틱을 알려주세요");
        assertThat(found.state()).isEqualTo("READY");
        assertThat(found.evidence().getFirst().labels()).containsExactly("STORY.UNSPECIFIED::부정");
        assertThatThrownBy(() -> service().retrieve(570, 7, id, "가".repeat(401))).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> service().retrieve(570, 7, id, "\ud800")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> service().retrieve(570, 7, id, "\u0000")).isInstanceOf(IllegalArgumentException.class);
    }
    @Test void regrettableArtworkDoesNotMatchEasyDifficultyThroughAnEmbeddedKoreanStem() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("2701", "그림체가 아쉬워요. 색이 아쉬운 합성 원문입니다.", 1, "NO_ASPECT_PREDICTED"));
        publish(directory, root);
        assertThat(service().retrieve(570, 7, id, "난이도").state()).isEqualTo("NO_RELEVANT_EVIDENCE");
    }
}
