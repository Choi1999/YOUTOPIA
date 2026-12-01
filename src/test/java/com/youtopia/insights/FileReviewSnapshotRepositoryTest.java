package com.youtopia.insights;

import static org.assertj.core.api.Assertions.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.*;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.RandomAccessFile;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class FileReviewSnapshotRepositoryTest {
    @TempDir Path directory;
    @Test void missingConfigurationEmptySourceFailedAnalysisAndCorruptionAreDistinct() throws Exception {
        assertThat(new FileReviewSnapshotRepository("").games().state()).isEqualTo("NOT_CONFIGURED");
        assertThat(new FileReviewSnapshotRepository(directory.resolve("absent")).games().state()).isEqualTo("NOT_CONFIGURED");
        var repo = new FileReviewSnapshotRepository(directory);
        assertThat(repo.games().state()).isEqualTo("NO_DATA");
        UUID id = UUID.randomUUID(); ObjectNode root = snapshot(id, 570);
        ((ArrayNode) root.path("reviews")).add(review("1001", "합성 실패입니다.", 1, "FAILED"));
        publish(directory, root); current(directory, 570, id);
        assertThat(repo.games().state()).isEqualTo("NOT_ANALYZED"); assertThat(repo.games().games()).isEmpty();
        Files.writeString(directory.resolve(id + ".sha256"), "0".repeat(64));
        assertThat(repo.select(570, null).state()).isEqualTo("SNAPSHOT_INVALID");
        assertThat(repo.games().state()).isEqualTo("SNAPSHOT_INVALID");
    }
    @Test void officialGenresAndOnlyActuallyAnalyzedGamesAreExposed() throws Exception {
        UUID good = UUID.randomUUID(), waiting = UUID.randomUUID();
        publish(directory, countedSnapshot(good, 570));
        ObjectNode second = snapshot(waiting, 730);
        ((ArrayNode) second.path("reviews")).add(review("1010", "합성 보류입니다.", 1, "ABSTAINED")); publish(directory, second);
        ObjectNode index = pointer(570, good); ((ObjectNode) index.path("games")).put("730", waiting.toString());
        Files.write(directory.resolve("current.json"), JSON.writeValueAsBytes(index));
        var list = new FileReviewSnapshotRepository(directory).games();
        assertThat(list.state()).isEqualTo("READY"); assertThat(list.games()).extracting(ReviewInsights.AvailableGame::appId).containsExactly(570L);
        assertThat(list.genres()).containsExactly(new ReviewInsights.Genre("1", "합성 공식 장르"));
    }
    @Test void labelsVersionStatusShaAndSourceScopeCannotBeSilentlyRepaired() throws Exception {
        List<java.util.function.Consumer<ObjectNode>> changes = List.of(
            n -> ((ObjectNode) n.path("model")).put("labelSchemaSha256", "b".repeat(64)),
            n -> ((ObjectNode) n.path("model")).put("version", "model-name-is-not-a-sha"),
            n -> ((ObjectNode) n.path("model")).put("qualityStatus", "VALIDATED"),
            n -> ((ObjectNode) n.path("source")).put("coverage", "COMPLETE"),
            n -> ((ObjectNode) n.path("game")).put("appId", 730),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("textSha256", "f".repeat(64)),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("status", "FAILED"),
            n -> ((ObjectNode) n.path("reviews").get(0)).putArray("labels").add("SOUND.INVENTED::긍정"),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("createdAt", TO.toString()),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("updatedAt", TO.plusSeconds(1).toString()),
            n -> ((ObjectNode) n.path("reviews").get(0)).put("authorSteamId", "synthetic-forbidden-field")
        );
        var repo = new FileReviewSnapshotRepository(directory);
        for (var change : changes) {
            UUID id = UUID.randomUUID(); ObjectNode node = countedSnapshot(id, 570); change.accept(node);
            publish(directory, node); assertThat(repo.select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
        }
    }
    @Test void duplicateReviewRevisionsAndDuplicateJsonFieldsAreRejected() throws Exception {
        UUID id = UUID.randomUUID(); ObjectNode node = countedSnapshot(id, 570);
        ((ArrayNode) node.path("reviews")).add(node.path("reviews").get(0).deepCopy()); publish(directory, node);
        var repo = new FileReviewSnapshotRepository(directory);
        assertThat(repo.select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
        Files.writeString(directory.resolve("current.json"), "{\"schema\":\"youtopia.review-insights.index.v1\",\"games\":{\"570\":\""+id+"\",\"570\":\""+id+"\"}}");
        assertThat(repo.select(570, null).state()).isEqualTo("SNAPSHOT_INVALID");
        Files.writeString(directory.resolve("current.json"), "{\"schema\":\"youtopia.review-insights.index.v1\",\"games\":{\"570\":\"bad-id\"}}");
        assertThat(repo.select(570, null).state()).isEqualTo("SNAPSHOT_INVALID");
    }
    @Test void fileBoundsAndSymlinksCannotExpandIntoUnboundedOrOtherFiles() throws Exception {
        var repo = new FileReviewSnapshotRepository(directory); UUID id = UUID.randomUUID();
        try (var file = new RandomAccessFile(directory.resolve(id + ".json").toFile(), "rw")) {
            file.setLength(FileReviewSnapshotRepository.MAX_SNAPSHOT_BYTES + 1L);
        }
        Files.writeString(directory.resolve(id + ".sha256"), "a".repeat(64));
        assertThat(repo.select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
        Files.delete(directory.resolve(id + ".json"));
        Path other = directory.resolve("other.json"); Files.writeString(other, "synthetic");
        Files.createSymbolicLink(directory.resolve(id + ".json"), other);
        assertThat(repo.select(570, id).state()).isEqualTo("SNAPSHOT_INVALID");
    }
    @Test void concurrentCurrentUpdatesNeverMixSnapshotLabelsCountsOrDigest() throws Exception {
        UUID first = UUID.randomUUID(), second = UUID.randomUUID();
        publish(directory, countedSnapshot(first, 570));
        ObjectNode next = snapshot(second, 570); ((ArrayNode) next.path("reviews"))
            .add(review("1101", "합성 두 번째 스냅샷의 음악입니다.", 1, "ANALYZED", MUSIC_NEG));
        publish(directory, next); current(directory, 570, first);
        var service = new ReviewInsightService(new FileReviewSnapshotRepository(directory));
        String firstDigest = service.view(570, 7, first).contextDigest(), secondDigest = service.view(570, 7, second).contextDigest();
        try (var pool = Executors.newFixedThreadPool(5)) {
            List<Callable<Void>> calls = new ArrayList<>();
            calls.add(() -> {
                for (int i = 0; i < 60; i++) {
                    Path temp = directory.resolve("pointer-next.json");
                    Files.write(temp, JSON.writeValueAsBytes(pointer(570, i % 2 == 0 ? first : second)));
                    Files.move(temp, directory.resolve("current.json"), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
                }
                return null;
            });
            for (int thread = 0; thread < 4; thread++) calls.add(() -> {
                for (int i = 0; i < 30; i++) {
                    var view = service.view(570, 7, null); assertThat(view.state()).isEqualTo("READY");
                    if (view.snapshotId().equals(first)) {
                        assertThat(view.counts().collected()).isEqualTo(6); assertThat(view.contextDigest()).isEqualTo(firstDigest);
                    } else {
                        assertThat(view.snapshotId()).isEqualTo(second); assertThat(view.counts().collected()).isEqualTo(1);
                        assertThat(view.contextDigest()).isEqualTo(secondDigest);
                    }
                }
                return null;
            });
            for (var result : pool.invokeAll(calls)) result.get();
        }
        current(directory, 570, second);
        assertThat(service.view(570, 7, first).snapshotId()).isEqualTo(first);
        assertThat(service.view(570, 7, first).contextDigest()).isEqualTo(firstDigest);
    }
}
