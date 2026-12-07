package com.youtopia.games.news;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.RandomAccessFile;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.FileTime;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Arrays;
import java.util.function.Consumer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class FileGameNewsServiceTest {
    static final ObjectMapper JSON = new ObjectMapper();
    static final Instant FETCHED = Instant.parse("2026-12-07T05:00:00Z");
    static final Clock CLOCK = Clock.fixed(FETCHED.plusSeconds(3600), ZoneOffset.UTC);
    @TempDir Path directory;

    static ObjectNode snapshot(long appId) {
        ObjectNode root = JSON.createObjectNode();
        root.put("schema", "youtopia.game-news.snapshot.v1");
        root.put("appId", appId);
        root.put("fetchedAt", FETCHED.toString());
        root.putObject("window").put("from", FETCHED.minusSeconds(30L * 86400).toString()).put("to", FETCHED.toString());
        root.put("collectionStatus", "BOUNDED_SAMPLE");
        root.put("sourceCoverage", "BOUNDED_FEED_SAMPLE");
        root.putObject("method").put("name", "STEAM_GET_NEWS_FOR_APP")
            .put("feed", "steam_community_announcements").put("requestedCount", 100)
            .put("maxPages", 3).put("pagesFetched", 1).put("returnedItems", 2)
            .put("acceptedItems", 1).put("discardedItems", 1).put("stopReason", "SHORT_PAGE");
        root.putArray("items").add(event("12345678901234567890", FETCHED.minusSeconds(1), appId));
        return root;
    }

    static ObjectNode event(String id, Instant date, long appId) {
        return JSON.createObjectNode().put("id", id).put("title", "합성 공식 공지 " + id)
            .put("url", "https://steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/" + id)
            .put("publishedAt", date.toString()).put("summary", "합성 공지의 짧은 설명입니다.")
            .put("sourceFeed", "steam_community_announcements");
    }

    void publish(ObjectNode root) throws Exception {
        publishBytes(JSON.writeValueAsBytes(root));
    }

    void publishBytes(byte[] payload) throws Exception {
        Files.write(directory.resolve("427520.json"), envelope(payload));
    }

    static byte[] envelope(byte[] payload) throws Exception {
        ObjectNode envelope = JSON.createObjectNode().put("schema", "youtopia.game-news.envelope.v1")
            .put("sha256", HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(payload)))
            .put("payloadBase64", Base64.getEncoder().encodeToString(payload));
        return JSON.writeValueAsBytes(envelope);
    }

    FileGameNewsService service() {
        return new FileGameNewsService(directory, CLOCK);
    }

    @Test void missingConfigurationUnpublishedAndUnavailableAreDistinctFromEmptySample() throws Exception {
        assertThat(new FileGameNewsService("", CLOCK).view(427520, 7).state()).isEqualTo("NOT_CONFIGURED");
        assertThat(new FileGameNewsService(directory.resolve("missing"), CLOCK).view(427520, 7).state()).isEqualTo("SOURCE_UNAVAILABLE");
        assertThat(service().view(427520, 7).state()).isEqualTo("NO_SNAPSHOT");
        assertThat(service().view(427520, 7).events()).isNull();
        ObjectNode root = snapshot(427520);
        ((ArrayNode) root.path("items")).removeAll();
        ((ObjectNode) root.path("method")).put("acceptedItems", 0).put("discardedItems", 2);
        publish(root);
        GameNews.View view = service().view(427520, 7);
        assertThat(view.state()).isEqualTo("NO_EVENTS_IN_SAMPLE");
        assertThat(view.events()).isEmpty();
        assertThat(view.sourceCoverage()).isEqualTo("BOUNDED_FEED_SAMPLE");
        assertThat(String.join(" ", view.limitations())).contains("전체 공지·패치 이력이 아닙니다");
    }

    @Test void validLegacyOfficialUrlAndExactSourceProvenanceArePreserved() throws Exception {
        publish(snapshot(427520));
        GameNews.View view = service().view(427520, 30);
        assertThat(view.state()).isEqualTo("READY");
        assertThat(view.appId()).isEqualTo(427520);
        assertThat(view.gameId()).isEqualTo("steam:427520");
        assertThat(view.asOf()).isEqualTo(FETCHED);
        assertThat(view.events().getFirst().id()).isEqualTo("12345678901234567890");
        assertThat(view.events().getFirst().url()).startsWith("https://steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/");
        assertThat(view.method().returnedItems()).isEqualTo(2);
        assertThat(view.method().discardedItems()).isEqualTo(1);
        assertThat(view.events().getFirst().sourceFeed()).isEqualTo("steam_community_announcements");
    }

    @Test void queryPeriodsAreAnchoredToStoredFetchAndHalfOpenBoundaries() throws Exception {
        ObjectNode root = snapshot(427520);
        ArrayNode items = (ArrayNode) root.path("items");
        items.removeAll();
        items.add(event("1", FETCHED.minusSeconds(7L * 86400), 427520));
        items.add(event("2", FETCHED.minusSeconds(7L * 86400 + 1), 427520));
        items.add(event("3", FETCHED.minusSeconds(30L * 86400), 427520));
        items.add(event("4", FETCHED, 427520));
        ((ObjectNode) root.path("method")).put("returnedItems", 4).put("acceptedItems", 4).put("discardedItems", 0);
        publish(root);
        GameNews.View seven = service().view(427520, 7);
        assertThat(seven.window().from()).isEqualTo(FETCHED.minusSeconds(7L * 86400));
        assertThat(seven.events()).extracting(GameNews.Event::id).containsExactly("1");
        assertThat(service().view(427520, 30).events()).extracting(GameNews.Event::id).containsExactly("1", "2", "3");
    }

    @Test void partialSampleRemainsPartialEvenWithNoSelectedEvents() throws Exception {
        ObjectNode root = snapshot(427520);
        root.put("collectionStatus", "PARTIAL");
        ((ObjectNode) root.path("method")).put("stopReason", "REQUEST_FAILED");
        ((ObjectNode) root.path("items").get(0)).put("publishedAt", FETCHED.minusSeconds(8L * 86400).toString());
        publish(root);
        assertThat(service().view(427520, 7).state()).isEqualTo("PARTIAL");
        assertThat(service().view(427520, 7).events()).isEmpty();
    }

    @Test void malformedSourceLineageOrCompletenessCannotBecomeSuccessfulZero() throws Exception {
        List<Consumer<ObjectNode>> changes = List.of(
            node -> node.put("appId", 548430),
            node -> node.put("fetchedAt", FETCHED.plusSeconds(7200).toString()),
            node -> node.put("sourceCoverage", "COMPLETE"),
            node -> node.put("collectionStatus", "COMPLETE"),
            node -> node.put("extra", "not permitted"),
            node -> ((ObjectNode) node.path("window")).put("from", FETCHED.minusSeconds(31L * 86400).toString()),
            node -> ((ObjectNode) node.path("method")).put("feed", "third_party_feed"),
            node -> ((ObjectNode) node.path("method")).put("discardedItems", 0),
            node -> ((ObjectNode) node.path("method")).put("stopReason", "REQUEST_FAILED"),
            node -> ((ObjectNode) node.path("items").get(0)).put("sourceFeed", "third_party_feed"),
            node -> ((ObjectNode) node.path("items").get(0)).put("id", 1234),
            node -> ((ObjectNode) node.path("items").get(0)).put("id", "18446744073709551616"),
            node -> ((ObjectNode) node.path("items").get(0)).put("id", "0"),
            node -> ((ObjectNode) node.path("items").get(0)).put("summary", "<script>unsafe</script>"),
            node -> ((ObjectNode) node.path("items").get(0)).put("publishedAt", FETCHED.plusSeconds(1).toString()),
            node -> ((ObjectNode) node.path("items").get(0)).put("publishedAt", FETCHED.minusSeconds(31L * 86400).toString())
        );
        for (Consumer<ObjectNode> change : changes) {
            ObjectNode root = snapshot(427520);
            change.accept(root);
            publish(root);
            assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
            assertThat(service().view(427520, 7).events()).isNull();
        }
    }

    @Test void duplicateIdsUnsafeUrlsAndOversizedTextInvalidateTheWholeSample() throws Exception {
        ObjectNode root = snapshot(427520);
        ((ArrayNode) root.path("items")).add(root.path("items").get(0).deepCopy());
        ((ObjectNode) root.path("method")).put("acceptedItems", 2).put("discardedItems", 0);
        publish(root);
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
        for (String url : List.of("http://store.steampowered.com/news/app/427520/view/1",
                "https://store.steampowered.com/news/app/548430/view/1", "https://evil.invalid/news/app/427520/view/1",
                "https://store.steampowered.com@evil.invalid/news/app/427520/view/1",
                "https://steamstore-a.akamaihd.net/not-announcements/1",
                "https://store.steampowered.com/news/app/427520/view/1?redirect=evil",
                "https://steamcommunity.com/games/427520/announcements/detail/1#unsafe")) {
            root = snapshot(427520);
            ((ObjectNode) root.path("items").get(0)).put("url", url);
            publish(root);
            assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
        }
        root = snapshot(427520);
        ((ObjectNode) root.path("items").get(0)).put("summary", "한".repeat(801));
        publish(root);
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void checksumDuplicateJsonInvalidBase64AndFileBoundsAreEnforced() throws Exception {
        publishBytes("{\"schema\":\"x\",\"schema\":\"y\"}".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
        publish(snapshot(427520));
        ObjectNode envelope = (ObjectNode) JSON.readTree(directory.resolve("427520.json").toFile());
        envelope.put("sha256", "0".repeat(64));
        Files.write(directory.resolve("427520.json"), JSON.writeValueAsBytes(envelope));
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
        envelope.put("payloadBase64", "invalid-base64");
        Files.write(directory.resolve("427520.json"), JSON.writeValueAsBytes(envelope));
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
        try (var file = new RandomAccessFile(directory.resolve("427520.json").toFile(), "rw")) {
            file.setLength(FileGameNewsService.MAX_ENVELOPE_BYTES + 1L);
        }
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void symlinkFilesAndDirectoriesNeverEscapeThePublishedDirectory() throws Exception {
        publish(snapshot(427520));
        Path target = directory.resolve("other.json");
        Files.move(directory.resolve("427520.json"), target);
        Files.createSymbolicLink(directory.resolve("427520.json"), target);
        assertThat(service().view(427520, 7).state()).isEqualTo("SNAPSHOT_INVALID");
        Path link = directory.resolve("linked");
        Files.createSymbolicLink(link, directory);
        assertThat(new FileGameNewsService(link, CLOCK).view(427520, 7).state()).isEqualTo("SOURCE_UNAVAILABLE");
    }

    @Test void readsThePythonPublisherEnvelopeWithKoreanAstralUnicodeAndUint64Identity() throws Exception {
        try (var fixture = getClass().getResourceAsStream("/game-news-python-envelope.json")) {
            assertThat(fixture).isNotNull();
            Files.write(directory.resolve("427520.json"), fixture.readAllBytes());
        }
        GameNews.View view = service().view(427520, 7);
        assertThat(view.state()).isEqualTo("READY");
        assertThat(view.events().getFirst().id()).isEqualTo("18446744073709551615");
        assertThat(view.events().getFirst().title()).isEqualTo("합성 한글 😀");
        assertThat(view.events().getFirst().summary()).isEqualTo("Unicode 교차 검증");
        assertThat(service().availability(427520, 7)).isEqualTo("AVAILABLE");
    }

    private void corruptPreservingIdentity(long appId) throws Exception {
        Path path = directory.resolve(appId + ".json");
        FileTime modified = Files.getLastModifiedTime(path);
        byte[] raw = Files.readAllBytes(path);
        Arrays.fill(raw, (byte) ' ');
        Files.write(path, raw);
        Files.setLastModifiedTime(path, modified);
    }

    @Test void unchangedVerifiedResultsAreReusedOnlyForOneSecondThenRevalidated() throws Exception {
        long[] ticker = {0};
        var cached = new FileGameNewsService(directory, CLOCK, () -> ticker[0]);
        publish(snapshot(427520));
        assertThat(cached.availability(427520, 7)).isEqualTo("AVAILABLE");
        corruptPreservingIdentity(427520);
        // Only the already validated immutable result can survive a same-inode
        // write that deliberately preserves size/mtime, and for less than 1s.
        ticker[0] = FileGameNewsService.CACHE_NANOS - 1;
        assertThat(cached.view(427520, 30).state()).isEqualTo("READY");
        ticker[0] = FileGameNewsService.CACHE_NANOS;
        assertThat(cached.view(427520, 30).state()).isEqualTo("SNAPSHOT_INVALID");
        assertThat(cached.availability(427520, 7)).isEqualTo("UNAVAILABLE");
    }

    @Test void atomicReplacementAndDeletionInvalidateVerifiedCacheImmediately() throws Exception {
        long[] ticker = {0};
        var cached = new FileGameNewsService(directory, CLOCK, () -> ticker[0]);
        publish(snapshot(427520));
        cached.view(427520, 7);
        Path target = directory.resolve("427520.json");
        FileTime modified = Files.getLastModifiedTime(target);
        ObjectNode next = snapshot(427520);
        ((ObjectNode) next.path("items").get(0)).put("title", "합성 새 공지");
        Path replacement = directory.resolve("next.json");
        Files.write(replacement, envelope(JSON.writeValueAsBytes(next)));
        Files.setLastModifiedTime(replacement, modified);
        Files.move(replacement, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        assertThat(cached.view(427520, 7).events().getFirst().title()).isEqualTo("합성 새 공지");
        Files.delete(target);
        assertThat(cached.view(427520, 7).state()).isEqualTo("NO_SNAPSHOT");
        assertThat(cached.availability(427520, 7)).isEqualTo("UNAVAILABLE");
    }

    @Test void cacheEntryLimitEvictsOldAppsInsteadOfRetainingAnUnboundedCatalog() throws Exception {
        var cached = new FileGameNewsService(directory, CLOCK, () -> 0);
        for (long appId = 1000; appId <= 1000 + FileGameNewsService.MAX_CACHE_ENTRIES; appId++) {
            Files.write(directory.resolve(appId + ".json"), envelope(JSON.writeValueAsBytes(snapshot(appId))));
            assertThat(cached.availability(appId, 7)).isEqualTo("AVAILABLE");
        }
        corruptPreservingIdentity(1000);
        assertThat(cached.view(1000, 7).state()).isEqualTo("SNAPSHOT_INVALID");
    }

    @Test void cacheByteLimitAppliesBeforeTheEntryLimitForLargeValidSamples() throws Exception {
        var cached = new FileGameNewsService(directory, CLOCK, () -> 0);
        for (long appId = 2000; appId < 2005; appId++) {
            ObjectNode root = snapshot(appId);
            ArrayNode items = (ArrayNode) root.path("items");
            items.removeAll();
            for (int index = 0; index < 300; index++) {
                items.add(event(Integer.toString(index + 1), FETCHED.minusSeconds(1), appId)
                    .put("title", "한".repeat(300)).put("summary", "글".repeat(800)));
            }
            ((ObjectNode) root.path("method")).put("pagesFetched", 3).put("returnedItems", 300)
                .put("acceptedItems", 300).put("discardedItems", 0).put("stopReason", "PAGE_LIMIT");
            byte[] raw = envelope(JSON.writeValueAsBytes(root));
            assertThat(raw.length).isGreaterThan((int) (FileGameNewsService.MAX_CACHE_BYTES / 5));
            assertThat(raw.length).isLessThanOrEqualTo(FileGameNewsService.MAX_ENVELOPE_BYTES);
            Files.write(directory.resolve(appId + ".json"), raw);
            assertThat(cached.availability(appId, 7)).isEqualTo("AVAILABLE");
        }
        corruptPreservingIdentity(2000);
        assertThat(cached.view(2000, 7).state()).isEqualTo("SNAPSHOT_INVALID");
    }
}
