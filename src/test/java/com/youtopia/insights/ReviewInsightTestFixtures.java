package com.youtopia.insights;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.UUID;

/** Invented text and IDs only; no source, pilot, model or held-out review data. */
final class ReviewInsightTestFixtures {
    static final ObjectMapper JSON = new ObjectMapper();
    static final Instant TO = Instant.parse("2026-11-30T00:00:00Z");
    static final String MUSIC_POS = "SOUND.MUSIC_BGM::긍정", MUSIC_NEG = "SOUND.MUSIC_BGM::부정";
    static ObjectNode snapshot(UUID id, long appId) {
        ObjectNode root = JSON.createObjectNode();
        root.put("schema", "youtopia.review-insights.snapshot.v1"); root.put("snapshotId", id.toString());
        root.put("generatedAt", TO.plusSeconds(60).toString()); root.put("language", "korean");
        ObjectNode game = root.putObject("game"); game.put("appId", appId); game.put("name", "합성 테스트 게임 " + appId);
        game.putArray("genres").addObject().put("id", "1").put("name", "합성 공식 장르");
        root.putObject("window").put("from", TO.minusSeconds(30L * 86400).toString()).put("to", TO.toString());
        root.putObject("source").put("platform", "STEAM").put("collectedAt", TO.toString())
            .put("selection", "PROVIDED_KOREAN_LIMITED").put("coverage", "PARTIAL");
        root.putObject("model").put("id", "synthetic-model-test").put("version", "a".repeat(64))
            .put("taxonomyVersion", "v0.6").put("labelSchemaSha256", FileReviewSnapshotRepository.LABEL_SCHEMA_SHA256)
            .put("threshold", 0.5).put("qualityStatus", "EXPERIMENTAL");
        root.putArray("reviews"); return root;
    }
    static ObjectNode review(String id, String text, int daysAgo, String status, String... labels) {
        ObjectNode row = JSON.createObjectNode(); row.put("reviewId", id); row.put("text", text);
        row.put("textSha256", FileReviewSnapshotRepository.sha256(text.getBytes(StandardCharsets.UTF_8)));
        row.put("createdAt", TO.minusSeconds(daysAgo * 86400L).toString());
        row.put("updatedAt", TO.minusSeconds(daysAgo * 86400L).plusSeconds(1).toString());
        row.put("votedUp", Integer.parseInt(id) % 2 == 0); row.putNull("playtimeAtReviewMinutes");
        row.putNull("playtimeTotalMinutes"); row.put("status", status);
        ArrayNode values = row.putArray("labels"); for (String label : labels) values.add(label);
        return row;
    }
    static ObjectNode countedSnapshot(UUID id, long appId) {
        ObjectNode node = snapshot(id, appId); ArrayNode rows = (ArrayNode) node.path("reviews");
        rows.add(review("1001", "😀 합성 음악 평가입니다. 조작 평가는 별도입니다.", 1, "ANALYZED", MUSIC_POS, "USABILITY.CONTROLS::부정"));
        rows.add(review("1002", "이 문장은 합성 양극 음악 평가입니다.", 2, "ANALYZED", MUSIC_POS, MUSIC_NEG));
        rows.add(review("1003", "합성 빈 예측입니다.", 3, "NO_ASPECT_PREDICTED"));
        rows.add(review("1004", "합성 실패 원문입니다.", 4, "FAILED"));
        rows.add(review("1005", "합성 보류 원문입니다.", 5, "ABSTAINED"));
        rows.add(review("1006", "합성 음악 부정 경계입니다.", 7, "ANALYZED", MUSIC_NEG));
        rows.add(review("1007", "합성 이전 기간 음악 평가입니다.", 8, "ANALYZED", MUSIC_POS));
        return node;
    }
    static void publish(Path dir, ObjectNode node) throws IOException {
        byte[] bytes = JSON.writeValueAsBytes(node); String id = node.path("snapshotId").textValue();
        Files.write(dir.resolve(id + ".json"), bytes);
        Files.writeString(dir.resolve(id + ".sha256"), FileReviewSnapshotRepository.sha256(bytes) + "\n");
    }
    static ObjectNode pointer(long appId, UUID id) {
        ObjectNode node = JSON.createObjectNode(); node.put("schema", "youtopia.review-insights.index.v1");
        node.putObject("games").put(Long.toString(appId), id.toString()); return node;
    }
    static void current(Path dir, long appId, UUID id) throws IOException {
        Files.write(dir.resolve("current.json"), JSON.writeValueAsBytes(pointer(appId, id)));
    }
}
