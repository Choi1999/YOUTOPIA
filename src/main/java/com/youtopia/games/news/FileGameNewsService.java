package com.youtopia.games.news;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.URI;
import java.math.BigInteger;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.nio.file.attribute.FileTime;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Comparator;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.function.LongSupplier;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** Bounded local reads only. The web process never contacts Steam or updates a snapshot. */
@Service
public class FileGameNewsService {
    static final String FEED = "steam_community_announcements";
    static final String COVERAGE = "BOUNDED_FEED_SAMPLE";
    static final int MAX_PAYLOAD_BYTES = 2 * 1024 * 1024;
    static final int MAX_ENVELOPE_BYTES = 3 * 1024 * 1024;
    static final int MAX_CACHE_ENTRIES = 32;
    static final long MAX_CACHE_BYTES = 6L * 1024 * 1024;
    static final long CACHE_NANOS = 1_000_000_000L;
    private static final Set<String> STOPS = Set.of("EMPTY_RESPONSE", "WINDOW_BOUNDARY", "SHORT_PAGE",
        "PAGE_LIMIT", "REQUEST_FAILED", "NON_ADVANCING_CURSOR");
    private static final Set<String> PARTIAL_STOPS = Set.of("REQUEST_FAILED", "NON_ADVANCING_CURSOR");
    private static final List<String> LIMITATIONS = List.of(
        "Steam 공식 공지 피드에서 제한된 요청 수로 수집한 표본입니다. 전체 공지·패치 이력이 아닙니다.",
        "공지가 표시되지 않아도 해당 기간에 공지나 업데이트가 없었다는 뜻은 아닙니다.",
        "공지 내용과 CCU·리뷰 변화 사이의 인과관계를 판정하지 않습니다.");
    private static final ObjectMapper JSON = new ObjectMapper(JsonFactory.builder()
        .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
        .streamReadConstraints(StreamReadConstraints.builder().maxNestingDepth(12)
            .maxStringLength(MAX_ENVELOPE_BYTES).maxNumberLength(20).build()).build())
        .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private final Path directory;
    private final Clock clock;
    private final LongSupplier ticker;
    private final Map<Long, Cached> cache = new LinkedHashMap<>(16, .75f, true);
    private long cachedBytes;

    private record Identity(Object key, long size, FileTime modifiedAt) {}
    private record Cached(Identity identity, long validatedAt, GameNews.View seven, GameNews.View thirty) {}

    @Autowired
    public FileGameNewsService(
            @Value("${youtopia.game-news.directory:${YOUTOPIA_GAME_NEWS_DIRECTORY:}}") String directory,
            Clock clock) {
        this(directory == null || directory.isBlank() ? null : Path.of(directory), clock);
    }

    public FileGameNewsService(Path directory, Clock clock) {
        this(directory, clock, System::nanoTime);
    }

    FileGameNewsService(Path directory, Clock clock, LongSupplier ticker) {
        this.directory = directory == null ? null : directory.toAbsolutePath().normalize();
        this.clock = clock;
        this.ticker = ticker;
    }

    public GameNews.View view(long appId, int days) {
        if (appId < 1 || appId > 4_294_967_295L || days != 7 && days != 30) {
            throw new IllegalArgumentException("Invalid game news request");
        }
        if (directory == null) {
            return unavailable("NOT_CONFIGURED", appId, days);
        }
        try {
            if (hasSymlink(directory) || !Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) {
                invalidate(appId);
                return unavailable("SOURCE_UNAVAILABLE", appId, days);
            }
            Path file = directory.resolve(appId + ".json");
            Identity before = identity(file);
            Cached previous = cached(appId, before);
            if (previous != null) {
                return days == 7 ? previous.seven() : previous.thirty();
            }
            JsonNode root = snapshot(appId);
            GameNews.View thirty = result(root, appId, 30);
            GameNews.View seven = result(root, appId, 7);
            Identity after = identity(file);
            if (before.equals(after) && before.key() != null) {
                remember(appId, new Cached(after, ticker.getAsLong(), seven, thirty));
            }
            return days == 7 ? seven : thirty;
        } catch (NoSuchFileException missing) {
            invalidate(appId);
            return unavailable("NO_SNAPSHOT", appId, days);
        } catch (InvalidSnapshot invalid) {
            invalidate(appId);
            return unavailable("SNAPSHOT_INVALID", appId, days);
        } catch (IOException | SecurityException failure) {
            invalidate(appId);
            return unavailable("SOURCE_UNAVAILABLE", appId, days);
        }
    }

    private synchronized Cached cached(long appId, Identity identity) {
        Cached entry = cache.get(appId);
        if (entry == null) {
            return null;
        }
        long age = ticker.getAsLong() - entry.validatedAt();
        if (identity.key() == null || !entry.identity().equals(identity) || age < 0 || age >= CACHE_NANOS
                || entry.thirty().asOf().isAfter(clock.instant())) {
            invalidate(appId);
            return null;
        }
        return entry;
    }

    private synchronized void remember(long appId, Cached entry) {
        invalidate(appId);
        cache.put(appId, entry);
        cachedBytes += entry.identity().size();
        var iterator = cache.entrySet().iterator();
        while (cache.size() > MAX_CACHE_ENTRIES || cachedBytes > MAX_CACHE_BYTES) {
            Cached removed = iterator.next().getValue();
            cachedBytes -= removed.identity().size();
            iterator.remove();
        }
    }

    private synchronized void invalidate(long appId) {
        Cached removed = cache.remove(appId);
        if (removed != null) {
            cachedBytes -= removed.identity().size();
        }
    }

    private static Identity identity(Path file) throws IOException {
        BasicFileAttributes attributes = Files.readAttributes(file, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
        if (!attributes.isRegularFile() || attributes.size() > MAX_ENVELOPE_BYTES) {
            throw new InvalidSnapshot();
        }
        return new Identity(attributes.fileKey(), attributes.size(), attributes.lastModifiedTime());
    }

    /** Availability describes this bounded stored sample, never all Steam events. */
    public String availability(long appId, int days) {
        return switch (view(appId, days).state()) {
            case "READY", "PARTIAL" -> "AVAILABLE";
            case "NO_EVENTS_IN_SAMPLE" -> "EMPTY";
            case "NOT_CONFIGURED" -> "NOT_CONFIGURED";
            default -> "UNAVAILABLE";
        };
    }

    private JsonNode snapshot(long appId) throws IOException {
        byte[] raw = bytes(directory.resolve(appId + ".json"));
        JsonNode envelope = parse(raw);
        fields(envelope, "schema", "sha256", "payloadBase64");
        if (!text(envelope, "schema", 80).equals("youtopia.game-news.envelope.v1")) {
            throw new InvalidSnapshot();
        }
        String expected = text(envelope, "sha256", 64);
        String encoded = text(envelope, "payloadBase64", MAX_ENVELOPE_BYTES);
        if (!expected.matches("[a-f0-9]{64}")) {
            throw new InvalidSnapshot();
        }
        byte[] payload;
        try {
            payload = Base64.getDecoder().decode(encoded);
        } catch (IllegalArgumentException malformed) {
            throw new InvalidSnapshot();
        }
        if (payload.length > MAX_PAYLOAD_BYTES || !sha256(payload).equals(expected)) {
            throw new InvalidSnapshot();
        }
        return parse(payload);
    }

    private GameNews.View result(JsonNode root, long appId, int days) {
        fields(root, "schema", "appId", "fetchedAt", "window", "collectionStatus", "sourceCoverage", "method", "items");
        if (!text(root, "schema", 80).equals("youtopia.game-news.snapshot.v1")
                || integer(root, "appId", 1, 4_294_967_295L) != appId
                || !text(root, "sourceCoverage", 40).equals(COVERAGE)) {
            throw new InvalidSnapshot();
        }
        Instant fetched = instant(root, "fetchedAt");
        if (fetched.isAfter(clock.instant())) {
            throw new InvalidSnapshot();
        }
        JsonNode rawWindow = root.path("window");
        fields(rawWindow, "from", "to");
        Instant from = instant(rawWindow, "from");
        Instant to = instant(rawWindow, "to");
        if (!to.equals(fetched) || !from.equals(to.minusSeconds(30L * 86400))) {
            throw new InvalidSnapshot();
        }
        String collection = text(root, "collectionStatus", 30);
        GameNews.Method method = method(root.path("method"));
        boolean partial = PARTIAL_STOPS.contains(method.stopReason());
        if (!collection.equals(partial ? "PARTIAL" : "BOUNDED_SAMPLE")) {
            throw new InvalidSnapshot();
        }
        JsonNode items = root.path("items");
        if (!items.isArray() || items.size() > 300 || items.size() != method.acceptedItems()) {
            throw new InvalidSnapshot();
        }
        Instant start = fetched.minusSeconds(days * 86400L);
        List<GameNews.Event> events = new ArrayList<>();
        Set<String> ids = new HashSet<>();
        for (JsonNode node : items) {
            GameNews.Event event = event(node, appId);
            if (!ids.add(event.id()) || event.publishedAt().isAfter(fetched) || event.publishedAt().isBefore(from)) {
                throw new InvalidSnapshot();
            }
            if (!event.publishedAt().isBefore(start) && event.publishedAt().isBefore(fetched)) {
                events.add(event);
            }
        }
        events.sort(Comparator.comparing(GameNews.Event::publishedAt).reversed().thenComparing(GameNews.Event::id));
        String state = partial ? "PARTIAL" : events.isEmpty() ? "NO_EVENTS_IN_SAMPLE" : "READY";
        return new GameNews.View(state, appId, "steam:" + appId, days, fetched,
            new GameNews.Window(start, fetched), COVERAGE, List.copyOf(events), method, LIMITATIONS, message(state));
    }

    private static GameNews.Method method(JsonNode node) {
        fields(node, "name", "feed", "requestedCount", "maxPages", "pagesFetched", "returnedItems",
            "acceptedItems", "discardedItems", "stopReason");
        String name = text(node, "name", 40);
        String feed = text(node, "feed", 50);
        int count = (int) integer(node, "requestedCount", 1, 100);
        int pages = (int) integer(node, "maxPages", 1, 3);
        int fetched = (int) integer(node, "pagesFetched", 1, pages);
        int returned = (int) integer(node, "returnedItems", 0, count * fetched);
        int accepted = (int) integer(node, "acceptedItems", 0, returned);
        int discarded = (int) integer(node, "discardedItems", 0, returned);
        String stop = text(node, "stopReason", 40);
        if (!name.equals("STEAM_GET_NEWS_FOR_APP") || !feed.equals(FEED) || !STOPS.contains(stop)
                || accepted + discarded != returned) {
            throw new InvalidSnapshot();
        }
        return new GameNews.Method(name, feed, count, pages, fetched, returned, accepted, discarded, stop);
    }

    private static GameNews.Event event(JsonNode node, long appId) {
        fields(node, "id", "title", "url", "publishedAt", "summary", "sourceFeed");
        String id = text(node, "id", 20);
        String url = text(node, "url", 500);
        if (!id.matches("[0-9]{1,20}") || new BigInteger(id).signum() <= 0
                || new BigInteger(id).compareTo(new BigInteger("18446744073709551615")) > 0 || !safeUrl(url, appId)
                || !text(node, "sourceFeed", 50).equals(FEED)) {
            throw new InvalidSnapshot();
        }
        return new GameNews.Event(id, plainText(node, "title", 300, false), url, instant(node, "publishedAt"),
            plainText(node, "summary", 800, true), FEED);
    }

    static boolean safeUrl(String value, long appId) {
        try {
            URI url = URI.create(value);
            if (!"https".equals(url.getScheme()) || url.getRawUserInfo() != null || url.getPort() != -1
                    || url.getRawQuery() != null || url.getRawFragment() != null || url.getHost() == null) {
                return false;
            }
            String path = url.getRawPath();
            return switch (url.getHost()) {
                case "store.steampowered.com" -> path.matches("/news/app/" + appId + "/view/[0-9]{1,20}/?");
                case "steamcommunity.com" -> path.matches("/games/" + appId + "/announcements/detail/[0-9]{1,20}/?");
                case "steamstore-a.akamaihd.net" -> path.matches("/news/externalpost/steam_community_announcements/[0-9]{1,20}/?");
                default -> false;
            };
        } catch (IllegalArgumentException malformed) {
            return false;
        }
    }

    private static GameNews.View unavailable(String state, long appId, int days) {
        return new GameNews.View(state, appId, "steam:" + appId, days, null, null, null, null, null,
            LIMITATIONS, message(state));
    }

    private static String message(String state) {
        return switch (state) {
            case "READY" -> "수집 표본에서 확인한 Steam 공식 공지입니다.";
            case "PARTIAL" -> "공지 수집이 일부만 완료되었습니다. 확보된 표본만 표시합니다.";
            case "NO_EVENTS_IN_SAMPLE" -> "선택 기간의 수집 표본에서 공식 공지가 확인되지 않았습니다.";
            case "NO_SNAPSHOT" -> "이 게임의 공지 수집 자료가 아직 게시되지 않았습니다.";
            case "NOT_CONFIGURED" -> "공지 자료 연결을 준비 중입니다.";
            case "SNAPSHOT_INVALID" -> "공지 자료를 검증하지 못했습니다. 잠시 후 다시 확인해 주세요.";
            default -> "공지 자료를 읽을 수 없습니다. 잠시 후 다시 확인해 주세요.";
        };
    }

    private static byte[] bytes(Path path) throws IOException {
        BasicFileAttributes attributes = Files.readAttributes(path, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
        if (!attributes.isRegularFile() || attributes.size() > MAX_ENVELOPE_BYTES) {
            throw new InvalidSnapshot();
        }
        try (var input = Files.newInputStream(path, StandardOpenOption.READ, LinkOption.NOFOLLOW_LINKS)) {
            byte[] raw = input.readNBytes(MAX_ENVELOPE_BYTES + 1);
            if (raw.length > MAX_ENVELOPE_BYTES) {
                throw new InvalidSnapshot();
            }
            return raw;
        }
    }

    private static boolean hasSymlink(Path path) {
        for (Path current = path; current != null; current = current.getParent()) {
            if (Files.isSymbolicLink(current)) {
                return true;
            }
        }
        return false;
    }

    private static JsonNode parse(byte[] raw) {
        try {
            JsonNode node = JSON.readTree(raw);
            if (node == null) {
                throw new InvalidSnapshot();
            }
            return node;
        } catch (IOException malformed) {
            throw new InvalidSnapshot();
        }
    }

    private static void fields(JsonNode node, String... names) {
        if (!node.isObject() || node.size() != names.length) {
            throw new InvalidSnapshot();
        }
        for (String name : names) {
            if (!node.has(name)) {
                throw new InvalidSnapshot();
            }
        }
    }

    private static String text(JsonNode node, String name, int maximum) {
        return text(node, name, maximum, false);
    }

    private static String text(JsonNode node, String name, int maximum, boolean allowEmpty) {
        JsonNode value = node.path(name);
        if (!value.isTextual() || value.textValue().codePointCount(0, value.textValue().length()) > maximum
                || !allowEmpty && value.textValue().isBlank()
                || value.textValue().codePoints().anyMatch(character -> Character.isISOControl(character)
                    && !Character.isWhitespace(character))) {
            throw new InvalidSnapshot();
        }
        return value.textValue();
    }

    private static String plainText(JsonNode node, String name, int maximum, boolean allowEmpty) {
        String value = text(node, name, maximum, allowEmpty);
        if (value.contains("<") || value.contains(">") || value.codePoints().anyMatch(character ->
                Character.isISOControl(character) || character >= 0xD800 && character <= 0xDFFF)) {
            throw new InvalidSnapshot();
        }
        return value;
    }

    private static long integer(JsonNode node, String name, long minimum, long maximum) {
        JsonNode value = node.path(name);
        if (!value.isIntegralNumber() || !value.canConvertToLong() || value.longValue() < minimum || value.longValue() > maximum) {
            throw new InvalidSnapshot();
        }
        return value.longValue();
    }

    private static Instant instant(JsonNode node, String name) {
        try {
            return Instant.parse(text(node, name, 50));
        } catch (java.time.DateTimeException invalid) {
            throw new InvalidSnapshot();
        }
    }

    private static String sha256(byte[] raw) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(raw));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private static final class InvalidSnapshot extends RuntimeException {}
}
