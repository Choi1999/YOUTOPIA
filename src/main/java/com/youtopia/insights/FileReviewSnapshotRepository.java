package com.youtopia.insights;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.DeserializationFeature;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Repository;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;

/** First storage adapter: bounded private files, no database or network access. */
@Repository
@ConditionalOnProperty(name = "youtopia.insights.storage", havingValue = "file", matchIfMissing = true)
public class FileReviewSnapshotRepository implements ReviewSnapshotRepository {
    public static final int MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024;
    public static final int MAX_REVIEWS = 5000;
    public static final int MAX_INDEX_GAMES = 1000;
    public static final int MAX_REVIEW_CODEPOINTS = 50_000;
    static final int MAX_INDEX_BYTES = 256 * 1024;
    static final long MAX_CATALOG_BYTES = 128L * 1024 * 1024;
    public static final String LABEL_SCHEMA_SHA256 = "fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c";
    static final String SNAPSHOT_SCHEMA = "youtopia.review-insights.snapshot.v1";
    static final String INDEX_SCHEMA = "youtopia.review-insights.index.v1";
    private static final ObjectMapper JSON = new ObjectMapper(JsonFactory.builder()
        .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION).build())
        .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    public record Leaf(String id, String label, String category) {}
    private static final Map<String, Leaf> LEAVES = taxonomy();
    private static final Set<String> LABELS = labels();
    private final Path directory;

    @Autowired
    public FileReviewSnapshotRepository(@Value("${youtopia.insights.directory:${YOUTOPIA_INSIGHTS_DIRECTORY:}}") String directory) {
        this.directory = directory == null || directory.isBlank() ? null : Path.of(directory).toAbsolutePath().normalize();
    }
    public FileReviewSnapshotRepository(Path directory) {
        this.directory = directory == null ? null : directory.toAbsolutePath().normalize();
    }
    public static Map<String, Leaf> leaves() { return LEAVES; }

    @Override public ReviewInsights.GameList games() {
        String unavailable = directoryState();
        if (unavailable != null) return catalog(unavailable, List.of());
        try {
            Map<Long, UUID> index = index();
            if (index.isEmpty()) return catalog("NO_DATA", List.of());
            List<ReviewInsights.AvailableGame> available = new ArrayList<>();
            boolean invalid = false, notAnalyzed = false;
            long bytes = 0;
            for (var entry : index.entrySet()) {
                Selection chosen;
                try {
                    Path file = member(entry.getValue() + ".json");
                    BasicFileAttributes attributes;
                    try { attributes = Files.readAttributes(file, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS); }
                    catch (NoSuchFileException missingSnapshot) { throw new InvalidSnapshot(); }
                    if (!attributes.isRegularFile()) throw new InvalidSnapshot();
                    bytes += attributes.size();
                    if (bytes > MAX_CATALOG_BYTES) throw new IOException("CATALOG_READ_LIMIT");
                    chosen = load(entry.getKey(), entry.getValue());
                } catch (InvalidSnapshot error) { invalid = true; continue; }
                Snapshot snapshot = chosen.snapshot();
                long analyzed = snapshot.reviews().stream().filter(Review::analyzed).count();
                if (analyzed == 0) { notAnalyzed |= !snapshot.reviews().isEmpty(); continue; }
                available.add(new ReviewInsights.AvailableGame(snapshot.appId(), snapshot.gameName(), snapshot.genres(),
                    snapshot.id(), snapshot.generatedAt(), snapshot.reviews().size(), snapshot.qualityStatus()));
            }
            available.sort(Comparator.comparing(ReviewInsights.AvailableGame::name).thenComparingLong(ReviewInsights.AvailableGame::appId));
            if (invalid) return catalog(available.isEmpty() ? "SNAPSHOT_INVALID" : "PARTIAL", available);
            return catalog(!available.isEmpty() ? "READY" : notAnalyzed ? "NOT_ANALYZED" : "NO_DATA", available);
        } catch (InvalidSnapshot error) { return catalog("SNAPSHOT_INVALID", List.of()); }
        catch (IOException | SecurityException error) { return catalog("SOURCE_UNAVAILABLE", List.of()); }
    }

    @Override public Selection select(long appId, UUID snapshotId) {
        if (appId < 1 || appId > 4_294_967_295L) throw new IllegalArgumentException("Invalid app ID");
        String state = directoryState();
        if (state != null) return new Selection(state, null, message(state));
        try {
            // Resolve current exactly once. An explicit prior immutable snapshot never rereads it.
            UUID chosen = snapshotId == null ? index().get(appId) : snapshotId;
            if (chosen == null) return new Selection("NO_DATA", null, message("NO_DATA"));
            return load(appId, chosen);
        } catch (InvalidSnapshot error) { return new Selection("SNAPSHOT_INVALID", null, message("SNAPSHOT_INVALID")); }
        catch (IOException | SecurityException error) { return new Selection("SOURCE_UNAVAILABLE", null, message("SOURCE_UNAVAILABLE")); }
    }

    private Selection load(long appId, UUID id) throws IOException {
        Path snapshotFile = member(id + ".json"), checksumFile = member(id + ".sha256");
        String expected; byte[] raw;
        try {
            expected = new String(bytes(checksumFile, 66), StandardCharsets.US_ASCII).strip();
            raw = bytes(snapshotFile, MAX_SNAPSHOT_BYTES);
        } catch (NoSuchFileException missingImmutableMember) { throw new InvalidSnapshot(); }
        if (!hex(expected)) throw new InvalidSnapshot();
        if (!sha256(raw).equals(expected)) throw new InvalidSnapshot();
        JsonNode node = parse(raw);
        Snapshot snapshot = snapshot(node, id, expected, false);
        if (snapshot.appId() != appId) throw new InvalidSnapshot();
        return new Selection("READY", snapshot, message("READY"));
    }

    private Map<Long, UUID> index() throws IOException {
        Path pointer = member("current.json");
        byte[] raw;
        try { raw = bytes(pointer, MAX_INDEX_BYTES); }
        catch (NoSuchFileException notPublished) { return Map.of(); }
        JsonNode node = parse(raw);
        fields(node, "schema", "games");
        if (!text(node, "schema", 80).equals(INDEX_SCHEMA) || !node.path("games").isObject()
                || node.path("games").size() > MAX_INDEX_GAMES) throw new InvalidSnapshot();
        Map<Long, UUID> result = new LinkedHashMap<>();
        Iterator<Map.Entry<String, JsonNode>> entries = node.path("games").fields();
        Set<UUID> used = new HashSet<>();
        while (entries.hasNext()) {
            var item = entries.next();
            if (!item.getKey().matches("[1-9][0-9]{0,9}")) throw new InvalidSnapshot();
            long appId;
            try { appId = Long.parseLong(item.getKey()); } catch (NumberFormatException error) { throw new InvalidSnapshot(); }
            if (appId > 4_294_967_295L || !item.getValue().isTextual()) throw new InvalidSnapshot();
            UUID id = fileUuid(item.getValue().textValue());
            if (!used.add(id)) throw new InvalidSnapshot();
            result.put(appId, id);
        }
        return result;
    }

    static Snapshot databaseSnapshot(byte[] raw, UUID id, long appId, String expected) {
        if (raw.length > MAX_SNAPSHOT_BYTES || !hex(expected) || !sha256(raw).equals(expected))
            throw new InvalidSnapshot();
        Snapshot snapshot = snapshot(parse(raw), id, expected, true);
        if (snapshot.appId() != appId) throw new InvalidSnapshot();
        return snapshot;
    }

    private static Snapshot snapshot(JsonNode root, UUID expectedId, String digest, boolean database) {
        fields(root, "schema", "snapshotId", "generatedAt", "game", "language", "window", "source", "model", "reviews");
        if (!text(root, "schema", 80).equals(SNAPSHOT_SCHEMA)
                || !fileUuid(text(root, "snapshotId", 36)).equals(expectedId)
                || !text(root, "language", 20).equals("korean")) throw new InvalidSnapshot();
        Instant generated = instant(root, "generatedAt");
        JsonNode game = root.path("game"); fields(game, "appId", "name", "genres");
        long appId = integer(game, "appId", 1, 4_294_967_295L);
        String name = text(game, "name", 240);
        JsonNode rawGenres = game.path("genres");
        if (!rawGenres.isArray() || rawGenres.size() > 32) throw new InvalidSnapshot();
        List<ReviewInsights.Genre> genres = new ArrayList<>(); Set<String> genreIds = new HashSet<>();
        for (JsonNode genre : rawGenres) {
            fields(genre, "id", "name"); String genreId = text(genre, "id", 64);
            if (!genreId.matches("[0-9]+") || !genreIds.add(genreId)) throw new InvalidSnapshot();
            genres.add(new ReviewInsights.Genre(genreId, text(genre, "name", 120)));
        }
        JsonNode rawWindow = root.path("window"); fields(rawWindow, "from", "to");
        Instant from = instant(rawWindow, "from"), to = instant(rawWindow, "to");
        if (!from.isBefore(to) || from.isBefore(to.minusSeconds((database ? 62L : 31L) * 86400))) throw new InvalidSnapshot();
        JsonNode source = root.path("source"); fields(source, "platform", "collectedAt", "selection", "coverage");
        Instant collected = instant(source, "collectedAt"); String selection = text(source, "selection", 50);
        String coverage = text(source, "coverage", 30);
        if (!text(source, "platform", 20).equals("STEAM")
                || !(database ? Set.of("PARTIAL", "COMPLETE_FOR_QUERY").contains(coverage) : coverage.equals("PARTIAL"))
                || !(database ? selection.equals("DATABASE_KOREAN_WINDOW")
                     : Set.of("RECENT_KOREAN_LIMITED", "PROVIDED_KOREAN_LIMITED").contains(selection))
                || collected.isBefore(to) || generated.isBefore(collected)) throw new InvalidSnapshot();
        JsonNode model = root.path("model");
        if (database) fields(model, "id", "version", "taxonomyVersion", "labelSchemaSha256", "threshold", "qualityStatus", "decisionKind");
        else fields(model, "id", "version", "taxonomyVersion", "labelSchemaSha256", "threshold", "qualityStatus");
        String modelId = text(model, "id", 160), modelVersion = text(model, "version", 64);
        String decision = database ? text(model, "decisionKind", 40) : "SIGMOID_MULTILABEL";
        Double threshold = null;
        if (decision.equals("SIGMOID_MULTILABEL") && model.path("threshold").isNumber()) {
            threshold = model.path("threshold").doubleValue();
            if (!Double.isFinite(threshold) || threshold < 0 || threshold > 1) throw new InvalidSnapshot();
        } else if (!(database && decision.equals("GENERATION_LABELS") && model.path("threshold").isNull())) {
            throw new InvalidSnapshot();
        }
        if (!modelId.matches(database ? "[A-Za-z0-9][A-Za-z0-9._:/+\\-]{0,159}"
                : "[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}") || !hex(modelVersion) || !text(model, "taxonomyVersion", 20).equals("v0.6")
                || !text(model, "labelSchemaSha256", 64).equals(LABEL_SCHEMA_SHA256)
                || !text(model, "qualityStatus", 30).equals("EXPERIMENTAL")) throw new InvalidSnapshot();
        JsonNode rawReviews = root.path("reviews");
        if (!rawReviews.isArray() || rawReviews.size() > MAX_REVIEWS) throw new InvalidSnapshot();
        List<Review> reviews = new ArrayList<>(); Set<String> reviewIds = new HashSet<>();
        for (JsonNode row : rawReviews) {
            fields(row, "reviewId", "text", "textSha256", "createdAt", "updatedAt", "votedUp",
                   "playtimeAtReviewMinutes", "playtimeTotalMinutes", "status", "labels");
            String reviewId = text(row, "reviewId", 20), body = text(row, "text", MAX_REVIEW_CODEPOINTS);
            if (!reviewId.matches("[1-9][0-9]{0,19}") || !reviewIds.add(reviewId)) throw new InvalidSnapshot();
            String bodyHash = text(row, "textSha256", 64);
            if (!hex(bodyHash) || !sha256(body.getBytes(StandardCharsets.UTF_8)).equals(bodyHash)) throw new InvalidSnapshot();
            Instant created = instant(row, "createdAt"), updated = instant(row, "updatedAt");
            if (created.isBefore(from) || !created.isBefore(to) || updated.isBefore(created) || updated.isAfter(collected)
                    || !row.path("votedUp").isBoolean()) throw new InvalidSnapshot();
            Long atReview = nullableInteger(row, "playtimeAtReviewMinutes"), total = nullableInteger(row, "playtimeTotalMinutes");
            if (atReview != null && total != null && total < atReview) throw new InvalidSnapshot();
            String status = text(row, "status", 30);
            JsonNode rawLabels = row.path("labels");
            if (!rawLabels.isArray() || rawLabels.size() > 146
                    || !Set.of("ANALYZED", "NO_ASPECT_PREDICTED", "FAILED", "ABSTAINED").contains(status)) throw new InvalidSnapshot();
            List<String> labels = new ArrayList<>(); Set<String> unique = new HashSet<>();
            for (JsonNode label : rawLabels) {
                if (!label.isTextual() || !LABELS.contains(label.textValue()) || !unique.add(label.textValue())) throw new InvalidSnapshot();
                labels.add(label.textValue());
            }
            if (status.equals("ANALYZED") != !labels.isEmpty()) throw new InvalidSnapshot();
            reviews.add(new Review(reviewId, body, bodyHash, created, updated, row.path("votedUp").booleanValue(),
                atReview, total, status, labels));
        }
        return new Snapshot(expectedId, digest, generated, appId, name, genres, new ReviewInsights.Window(from, to), collected,
            selection, "korean", modelId, modelVersion, "v0.6", LABEL_SCHEMA_SHA256,
            threshold, "EXPERIMENTAL", reviews, coverage);
    }

    private String directoryState() {
        try {
            if (directory == null) return "NOT_CONFIGURED";
            var attributes = Files.readAttributes(directory, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
            if (!attributes.isDirectory() || attributes.isSymbolicLink()) return "SOURCE_UNAVAILABLE";
            return null;
        } catch (NoSuchFileException missingDirectory) { return "NOT_CONFIGURED"; }
        catch (IOException | SecurityException error) { return "SOURCE_UNAVAILABLE"; }
    }
    private Path member(String name) throws IOException {
        Path path = directory.resolve(name).normalize();
        if (!path.getParent().equals(directory) || Files.isSymbolicLink(path)) throw new InvalidSnapshot();
        return path;
    }
    private static byte[] bytes(Path path, int maximum) throws IOException {
        var attributes = Files.readAttributes(path, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
        if (!attributes.isRegularFile() || attributes.size() > maximum) throw new InvalidSnapshot();
        try (InputStream stream = Files.newInputStream(path, LinkOption.NOFOLLOW_LINKS)) {
            byte[] bytes = stream.readNBytes(maximum + 1);
            if (bytes.length > maximum) throw new InvalidSnapshot();
            return bytes;
        }
    }
    private static JsonNode parse(byte[] bytes) {
        try { return JSON.readTree(bytes); } catch (IOException | RuntimeException error) { throw new InvalidSnapshot(); }
    }
    private static void fields(JsonNode object, String... names) {
        if (object == null || !object.isObject()) throw new InvalidSnapshot();
        Set<String> expected = Set.of(names), actual = new HashSet<>(); object.fieldNames().forEachRemaining(actual::add);
        if (!actual.equals(expected)) throw new InvalidSnapshot();
    }
    private static String text(JsonNode object, String name, int maximum) {
        JsonNode value = object.path(name);
        if (!value.isTextual() || value.textValue().isBlank()
                || value.textValue().codePointCount(0, value.textValue().length()) > maximum
                || value.textValue().codePoints().anyMatch(c -> c == 0 || (c >= 0xd800 && c <= 0xdfff))) throw new InvalidSnapshot();
        return value.textValue();
    }
    private static long integer(JsonNode object, String name, long minimum, long maximum) {
        JsonNode value = object.path(name);
        if (!value.isIntegralNumber() || !value.canConvertToLong() || value.longValue() < minimum || value.longValue() > maximum)
            throw new InvalidSnapshot();
        return value.longValue();
    }
    private static Long nullableInteger(JsonNode object, String name) {
        return object.path(name).isNull() ? null : integer(object, name, 0, 100_000_000L);
    }
    private static Instant instant(JsonNode object, String name) {
        try {
            String value = text(object, name, 50);
            if (!value.endsWith("Z")) throw new InvalidSnapshot();
            Instant result = Instant.parse(value);
            if (result.isBefore(Instant.parse("2000-01-01T00:00:00Z")) || result.isAfter(Instant.parse("2100-01-01T00:00:00Z")))
                throw new InvalidSnapshot();
            return result;
        } catch (RuntimeException error) { throw new InvalidSnapshot(); }
    }
    public static UUID uuid(String value) {
        if (value == null || !value.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"))
            throw new IllegalArgumentException("Invalid snapshot ID");
        return UUID.fromString(value);
    }
    private static UUID fileUuid(String value) {
        try { return uuid(value); } catch (IllegalArgumentException error) { throw new InvalidSnapshot(); }
    }
    private static boolean hex(String value) { return value != null && value.matches("[0-9a-f]{64}"); }
    public static String sha256(byte[] bytes) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes)); }
        catch (NoSuchAlgorithmException impossible) { throw new IllegalStateException(impossible); }
    }
    private static ReviewInsights.GameList catalog(String state, List<ReviewInsights.AvailableGame> games) {
        Map<String, ReviewInsights.Genre> genres = new TreeMap<>();
        games.forEach(game -> game.genres().forEach(genre -> genres.putIfAbsent(genre.id(), genre)));
        return new ReviewInsights.GameList(state, games, List.copyOf(genres.values()), message(state));
    }
    public static String message(String state) {
        return switch (state) {
            case "READY" -> "공개된 모델 분석 자료입니다.";
            case "PARTIAL" -> "일부 게임의 분석 자료를 확인할 수 없습니다. 확인된 게임만 표시합니다.";
            case "NO_DATA" -> "해당 범위에 공개된 리뷰 분석 자료가 없습니다.";
            case "NOT_ANALYZED" -> "수집 자료는 있지만 완료된 모델 분석이 없습니다.";
            case "NOT_CONFIGURED" -> "리뷰 분석 자료가 아직 연결되지 않았습니다.";
            case "SNAPSHOT_INVALID" -> "분석 자료의 무결성 또는 버전을 확인할 수 없습니다.";
            default -> "분석 자료를 읽을 수 없습니다.";
        };
    }
    private static Map<String, Leaf> taxonomy() {
        try (InputStream stream = FileReviewSnapshotRepository.class.getResourceAsStream("/review-insights-taxonomy-v06.json")) {
            if (stream == null) throw new IllegalStateException("Missing insights taxonomy");
            JsonNode resource = JSON.readTree(stream);
            if (!LABEL_SCHEMA_SHA256.equals(resource.path("labelSchemaSha256").textValue())
                    || resource.path("leaves").size() != 73) throw new IllegalStateException("Invalid insights taxonomy");
            Map<String, Leaf> result = new LinkedHashMap<>();
            for (JsonNode row : resource.path("leaves")) {
                Leaf leaf = new Leaf(row.path("leafId").textValue(), row.path("label").textValue(), row.path("category").textValue());
                if (result.put(leaf.id(), leaf) != null) throw new IllegalStateException("Duplicate taxonomy leaf");
            }
            return Map.copyOf(result);
        } catch (IOException error) { throw new IllegalStateException("Invalid insights taxonomy", error); }
    }
    private static Set<String> labels() {
        Set<String> labels = new HashSet<>();
        LEAVES.keySet().forEach(leaf -> { labels.add(leaf + "::긍정"); labels.add(leaf + "::부정"); });
        return Set.copyOf(labels);
    }
    private static final class InvalidSnapshot extends RuntimeException {}
}
