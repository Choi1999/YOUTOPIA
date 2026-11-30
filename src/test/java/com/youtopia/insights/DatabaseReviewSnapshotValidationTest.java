package com.youtopia.insights;

import static org.assertj.core.api.Assertions.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.*;

import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.List;
import java.util.UUID;
import java.util.function.Consumer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** Synthetic DB publications only: no production database, corpus, model or API. */
class DatabaseReviewSnapshotValidationTest {
    @TempDir Path directory;

    static ObjectNode databaseSnapshot(UUID id, long appId) {
        ObjectNode root = countedSnapshot(id, appId);
        ((ObjectNode) root.path("source")).put("selection", "DATABASE_KOREAN_WINDOW");
        ((ObjectNode) root.path("model")).put("decisionKind", "SIGMOID_MULTILABEL");
        return root;
    }
    private static ReviewSnapshotRepository.Snapshot load(ObjectNode root) throws Exception {
        byte[] bytes = JSON.writeValueAsBytes(root);
        return FileReviewSnapshotRepository.databaseSnapshot(bytes, UUID.fromString(root.path("snapshotId").asText()),
            root.path("game").path("appId").longValue(), FileReviewSnapshotRepository.sha256(bytes));
    }

    @Test void databasePublicationPreservesBothCoverageStatesAndRawReviewMetadata() throws Exception {
        UUID id = UUID.randomUUID();
        for (String coverage : List.of("PARTIAL", "COMPLETE_FOR_QUERY")) {
            ObjectNode root = databaseSnapshot(id, 570);
            ((ObjectNode) root.path("source")).put("coverage", coverage);
            ObjectNode row = (ObjectNode) root.path("reviews").get(0);
            row.put("playtimeAtReviewMinutes", 20).put("playtimeTotalMinutes", 70);
            var parsed = load(root);
            assertThat(parsed.coverage()).isEqualTo(coverage);
            assertThat(parsed.selection()).isEqualTo("DATABASE_KOREAN_WINDOW");
            assertThat(parsed.threshold()).isEqualTo(.5);
            assertThat(parsed.reviews()).hasSize(7);
            assertThat(parsed.reviews().getFirst().createdAt()).isEqualTo(TO.minusSeconds(86400));
            assertThat(parsed.reviews().getFirst().updatedAt()).isEqualTo(TO.minusSeconds(86400).plusSeconds(1));
            assertThat(parsed.reviews().getFirst().votedUp()).isFalse();
            assertThat(parsed.reviews().getFirst().playtimeAtReviewMinutes()).isEqualTo(20L);
            assertThat(parsed.reviews().getFirst().playtimeTotalMinutes()).isEqualTo(70L);
            assertThat(parsed.reviews().get(1).labels()).containsExactly(MUSIC_POS, MUSIC_NEG);
        }
    }

    @Test void generationLabelsHaveNoInventedSigmoidThresholdAndDoNotRelaxTheFileContract() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = databaseSnapshot(id, 570);
        ((ObjectNode) root.path("model")).put("decisionKind", "GENERATION_LABELS").putNull("threshold");
        assertThat(load(root).threshold()).isNull();
        publish(directory, root);
        assertThat(new FileReviewSnapshotRepository(directory).select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
        ((ObjectNode) root.path("source")).put("selection", "PROVIDED_KOREAN_LIMITED");
        ((ObjectNode) root.path("model")).remove("decisionKind");
        publish(directory, root);
        assertThat(new FileReviewSnapshotRepository(directory).select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void databaseAdapterModelIdentityDoesNotRelaxThePinnedFileIdentityFormat() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = databaseSnapshot(id, 570);
        ((ObjectNode) root.path("model")).put("id", "Qwen/Qwen3-4B-Instruct-2507+human-qlora");
        assertThat(load(root).modelId()).isEqualTo("Qwen/Qwen3-4B-Instruct-2507+human-qlora");
        ((ObjectNode) root.path("model")).remove("decisionKind");
        ((ObjectNode) root.path("source")).put("selection", "PROVIDED_KOREAN_LIMITED");
        publish(directory, root);
        assertThat(new FileReviewSnapshotRepository(directory).select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void twoMonthDatabaseWindowDoesNotWidenTheExistingFileWindow() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode database = databaseSnapshot(id, 570);
        ((ObjectNode) database.path("window")).put("from", TO.minusSeconds(62L * 86400).toString());
        assertThat(load(database).window().from()).isEqualTo(TO.minusSeconds(62L * 86400));
        ((ObjectNode) database.path("window")).put("from", TO.minusSeconds(62L * 86400 + 1).toString());
        assertThatThrownBy(() -> load(database)).isInstanceOf(RuntimeException.class);

        ObjectNode file = countedSnapshot(id, 570);
        ((ObjectNode) file.path("window")).put("from", TO.minusSeconds(31L * 86400).toString());
        publish(directory, file); var repository = new FileReviewSnapshotRepository(directory);
        assertThat(repository.select(570, id).state()).isEqualTo("READY");
        ((ObjectNode) file.path("window")).put("from", TO.minusSeconds(31L * 86400 + 1).toString());
        publish(directory, file);
        assertThat(repository.select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void decisionKindAndThresholdMustAgreeRatherThanGuessingTheDecisionRule() throws Exception {
        List<Consumer<ObjectNode>> invalid = List.of(
            n -> ((ObjectNode) n.path("model")).putNull("threshold"),
            n -> ((ObjectNode) n.path("model")).put("threshold", "0.5"),
            n -> ((ObjectNode) n.path("model")).put("threshold", -0.01),
            n -> ((ObjectNode) n.path("model")).put("threshold", 1.01),
            n -> ((ObjectNode) n.path("model")).put("threshold", Double.NaN),
            n -> ((ObjectNode) n.path("model")).put("decisionKind", "GENERATION_LABELS"),
            n -> ((ObjectNode) n.path("model")).put("decisionKind", "UNKNOWN"),
            n -> ((ObjectNode) n.path("model")).remove("decisionKind")
        );
        for (int i = 0; i < invalid.size(); i++) {
            ObjectNode root = databaseSnapshot(UUID.randomUUID(), 570); invalid.get(i).accept(root);
            assertThatThrownBy(() -> load(root)).as("invalid decision/threshold case %s", i).isInstanceOf(RuntimeException.class);
        }
        for (double threshold : List.of(0., 1.)) {
            ObjectNode root = databaseSnapshot(UUID.randomUUID(), 570);
            ((ObjectNode) root.path("model")).put("threshold", threshold);
            assertThat(load(root).threshold()).isEqualTo(threshold);
        }
    }

    @Test void databaseAndFileSourceContractsCannotClaimEachOthersCoverageOrSelection() throws Exception {
        for (String selection : List.of("RECENT_KOREAN_LIMITED", "PROVIDED_KOREAN_LIMITED", "ALL_REVIEWS")) {
            ObjectNode root = databaseSnapshot(UUID.randomUUID(), 570);
            ((ObjectNode) root.path("source")).put("selection", selection);
            assertThatThrownBy(() -> load(root)).isInstanceOf(RuntimeException.class);
        }
        for (String coverage : List.of("COMPLETE", "UNKNOWN", "")) {
            ObjectNode root = databaseSnapshot(UUID.randomUUID(), 570);
            ((ObjectNode) root.path("source")).put("coverage", coverage);
            assertThatThrownBy(() -> load(root)).isInstanceOf(RuntimeException.class);
        }
        UUID id = UUID.randomUUID(); ObjectNode file = countedSnapshot(id, 570);
        ((ObjectNode) file.path("source")).put("coverage", "COMPLETE_FOR_QUERY"); publish(directory, file);
        assertThat(new FileReviewSnapshotRepository(directory).select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void envelopeIdentityHashAndByteLimitAreCheckedBeforeUsingDatabaseContent() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode root = databaseSnapshot(id, 570);
        byte[] raw = JSON.writeValueAsBytes(root); String hash = FileReviewSnapshotRepository.sha256(raw);
        assertThatThrownBy(() -> FileReviewSnapshotRepository.databaseSnapshot(raw, id, 570, "0".repeat(64)))
            .isInstanceOf(RuntimeException.class);
        assertThatThrownBy(() -> FileReviewSnapshotRepository.databaseSnapshot(raw, id, 570, "not-a-digest"))
            .isInstanceOf(RuntimeException.class);
        assertThatThrownBy(() -> FileReviewSnapshotRepository.databaseSnapshot(raw, UUID.randomUUID(), 570, hash))
            .isInstanceOf(RuntimeException.class);
        assertThatThrownBy(() -> FileReviewSnapshotRepository.databaseSnapshot(raw, id, 730, hash))
            .isInstanceOf(RuntimeException.class);
        byte[] oversized = new byte[FileReviewSnapshotRepository.MAX_SNAPSHOT_BYTES + 1];
        assertThatThrownBy(() -> FileReviewSnapshotRepository.databaseSnapshot(oversized, id, 570, hash))
            .isInstanceOf(RuntimeException.class);
    }

    @Test void databaseParserStillRejectsDuplicateJsonFieldsAndInventedLabelsOrReviewRevisions() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode node = databaseSnapshot(id, 570);
        String text = JSON.writeValueAsString(node).replace("\"language\":\"korean\"",
            "\"language\":\"korean\",\"language\":\"korean\"");
        byte[] duplicate = text.getBytes(StandardCharsets.UTF_8);
        assertThatThrownBy(() -> FileReviewSnapshotRepository.databaseSnapshot(duplicate, id, 570,
            FileReviewSnapshotRepository.sha256(duplicate))).isInstanceOf(RuntimeException.class);
        List<Consumer<ObjectNode>> invalid = List.of(
            n -> n.put("unknown", "synthetic"),
            n -> ((ArrayNode) n.path("reviews")).add(n.path("reviews").get(0).deepCopy()),
            n -> ((ObjectNode) n.path("reviews").get(0)).putArray("labels").add("SOUND.INVENTED::긍정"),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("textSha256", "0".repeat(64)),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("createdAt", TO.toString()),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("updatedAt", TO.plusSeconds(1).toString()),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("status", "FAILED")
        );
        for (int i = 0; i < invalid.size(); i++) {
            ObjectNode root = databaseSnapshot(id, 570); invalid.get(i).accept(root);
            assertThatThrownBy(() -> load(root)).as("invalid review/envelope case %s", i).isInstanceOf(RuntimeException.class);
        }
    }
}
