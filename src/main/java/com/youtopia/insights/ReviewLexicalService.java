package com.youtopia.insights;

import com.youtopia.steam.service.CcuRequestBudget;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

@Service
public class ReviewLexicalService {
    public static final String METHOD = "review-eojeol-incidence-v1";
    private static final String STOP_POLICY = "fixed-korean-general-words-v1";
    private static final int MAX_TERMS = 30, MAX_POOL = 50_000;
    private static final long DAY = 86400L;
    private static final ZoneId ZONE = ZoneId.of("Asia/Seoul");
    private static final Pattern TOKEN = Pattern.compile("[\\p{IsHangul}A-Za-z]+");
    private static final Pattern CANDIDATE = Pattern.compile("[\\p{IsHangul}A-Za-z0-9]+");
    private static final Pattern CHUNK = Pattern.compile("\\S+");
    private static final Set<String> STOP_WORDS = Set.of(
        "게임", "리뷰", "평가", "정말", "너무", "그냥", "하는", "하고", "이거", "저거", "그리고", "하지만",
        "때문에", "있습니다", "합니다", "에서", "으로", "이런", "저런", "관련", "해당", "대한", "것은", "것이",
        "것을", "있는", "없는", "저는", "나는", "이게", "그게", "진짜", "다시", "아주", "매우");
    private static final List<String> LIMITATIONS = List.of(
        "형태소 분석이나 의미·감성 모델이 아닌 어절 빈도입니다. 한 리뷰에서 같은 어절은 한 번만 셉니다.",
        "NFKC 사본에서 한글·영문 어절을 추출하고 영문 소문자화 후 고정 일반어 목록을 제외합니다. 원문은 바꾸지 않습니다.",
        "URL·이메일·숫자와 2자 미만·32자 초과 어절은 제외합니다. 조사·활용형·동의어는 합치지 않습니다.",
        "분모는 같은 기간의 고유 원문 리뷰 수입니다. 모델의 성공·실패·빈 예측·보류와 무관하며 어절 자체는 긍정·부정 판정이 아닙니다.",
        "작성 시각(createdAt)의 반개구간 [시작, 종료)으로 집계합니다. 수정·수집·분석 시각은 새 리뷰 작성일이 아닙니다.",
        "부분 수집 표본의 빈도와 이전 표본 비교입니다. 전체 이용자 여론·시장 유행·원인 또는 공식 게임 이벤트를 뜻하지 않습니다.",
        "이전 같은 길이 기간이 보관 범위 안에 있을 때만 이전 건수를 제공합니다. 이전 표본이 없으면 새 등장 여부를 판단하지 않습니다.");
    private final ReviewSnapshotRepository repository;
    private final CcuRequestBudget budget;

    @Autowired
    public ReviewLexicalService(ReviewSnapshotRepository repository, CcuRequestBudget budget) {
        this.repository = repository;
        this.budget = budget;
    }
    /** Owned in-memory tests only; production shares the bounded source-query budget. */
    ReviewLexicalService(ReviewSnapshotRepository repository) { this(repository, null); }

    public ReviewLexical.View view(long appId, int days, UUID snapshotId, String term) {
        if (appId < 1 || appId > 4_294_967_295L || days != 7 && days != 30)
            throw new IllegalArgumentException("Invalid keyword scope");
        String selected = selectedTerm(term);
        if (budget != null) budget.acquire();
        var selection = repository.select(appId, snapshotId);
        if (!"READY".equals(selection.state()))
            return unavailable(selection.state(), appId, days, snapshotId, selected, selection.message());
        var snapshot = selection.snapshot();
        Instant to = snapshot.window().to();
        Instant requested = to.minusSeconds(days * DAY);
        Instant from = requested.isBefore(snapshot.window().from()) ? snapshot.window().from() : requested;
        var window = new ReviewInsights.Window(from, to);
        var previousWindow = new ReviewInsights.Window(requested.minusSeconds(days * DAY), requested);
        boolean currentCovered = !requested.isBefore(snapshot.window().from());
        boolean previousCovered = !previousWindow.from().isBefore(snapshot.window().from());
        var unique = ReviewInsightService.uniqueReviews(snapshot);
        if (unique.size() > FileReviewSnapshotRepository.MAX_REVIEWS)
            return unavailable("LIMIT_EXCEEDED", appId, days, snapshot.id(), selected, "어절 집계 원천 한도를 초과했습니다.");
        Map<String, Integer> current = new TreeMap<>(), previous = new TreeMap<>();
        Map<String, int[]> daily = dailyWindows(window);
        Set<String> pool = new HashSet<>();
        int total = 0, currentCount = 0, previousCount = 0;
        long bytes = 0;
        for (var review : unique) {
            if (!inside(review.createdAt(), snapshot.window())) continue;
            total++;
            bytes += review.text().getBytes(StandardCharsets.UTF_8).length;
            if (bytes > FileReviewSnapshotRepository.MAX_SNAPSHOT_BYTES)
                return unavailable("LIMIT_EXCEEDED", appId, days, snapshot.id(), selected, "어절 집계 원천 한도를 초과했습니다.");
            boolean inCurrent = inside(review.createdAt(), window);
            boolean inPrevious = previousCovered && inside(review.createdAt(), previousWindow);
            if (!inCurrent && !inPrevious) continue;
            Set<String> words;
            try { words = words(review.text(), pool); }
            catch (VocabularyLimit error) {
                return unavailable("LIMIT_EXCEEDED", appId, days, snapshot.id(), selected, "어절 종류 한도를 초과했습니다. 일부 결과로 대체하지 않습니다.");
            }
            if (inCurrent) {
                currentCount++;
                words.forEach(word -> current.merge(word, 1, Integer::sum));
                int[] count = daily.get(review.createdAt().atZone(ZONE).toLocalDate().toString());
                count[0]++;
                if (selected != null && words.contains(selected)) count[1]++;
            } else {
                previousCount++;
                words.forEach(word -> previous.merge(word, 1, Integer::sum));
            }
        }
        List<ReviewLexical.Term> terms = new ArrayList<>();
        final int denominator = currentCount, previousDenominator = previousCount;
        current.entrySet().stream().sorted(Map.Entry.<String, Integer>comparingByValue().reversed()
            .thenComparing(Map.Entry.comparingByKey())).limit(MAX_TERMS).forEach(entry -> {
                int earlier = previous.getOrDefault(entry.getKey(), 0);
                terms.add(new ReviewLexical.Term(entry.getKey(), entry.getValue(), entry.getValue() * 100.0 / denominator,
                    previousCovered ? earlier : null,
                    previousCovered && previousDenominator > 0 ? earlier * 100.0 / previousDenominator : null,
                    previousCovered && previousDenominator > 0 ? earlier == 0 : null));
            });
        String comparison = !previousCovered ? "BASELINE_UNAVAILABLE" : previousCount == 0 ? "EMPTY_BASELINE" : "SAMPLE_COMPARISON";
        String digest = FileReviewSnapshotRepository.sha256((snapshot.sha256() + "\n" + days + "\n" + from + "\n" + to
            + "\n" + METHOD + "\n" + STOP_POLICY + "\n" + selected).getBytes(StandardCharsets.UTF_8));
        String state = currentCount == 0 ? "NO_DATA" : "READY";
        return new ReviewLexical.View(state, appId, days, snapshot.id(), digest, snapshot.generatedAt(), window,
            snapshot.window(), snapshot.coverage(), METHOD, STOP_POLICY, true, total, currentCount, currentCovered,
            previousWindow, previousCovered, previousCovered ? previousCount : null, comparison,
            terms, selected, daily(window, daily, selected), LIMITATIONS,
            currentCount == 0 ? "선택 기간에 보관된 리뷰가 없습니다." : "보관된 한국어 리뷰의 어절 등장 빈도입니다.");
    }

    private static String selectedTerm(String term) {
        if (term == null) return null;
        if (term.length() > 128) throw new IllegalArgumentException("Invalid keyword term");
        String value = Normalizer.normalize(term, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        int length = value.codePointCount(0, value.length());
        if (length < 2 || length > 32 || !TOKEN.matcher(value).matches() || STOP_WORDS.contains(value))
            throw new IllegalArgumentException("Invalid keyword term");
        return value;
    }

    private static Set<String> words(String text, Set<String> pool) {
        String normalized = Normalizer.normalize(text, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        var chunks = CHUNK.matcher(normalized);
        Set<String> values = new HashSet<>();
        while (chunks.find()) {
            String chunk = chunks.group();
            // A whitespace scan avoids quadratic email detection in a long address-free source word.
            if (chunk.contains("@") || chunk.contains("https://") || chunk.contains("http://") || chunk.contains("www.")) continue;
            var matcher = CANDIDATE.matcher(chunk);
            while (matcher.find()) {
                String word = matcher.group();
                int length = word.codePointCount(0, word.length());
                if (length < 2 || length > 32 || !TOKEN.matcher(word).matches() || STOP_WORDS.contains(word)) continue;
                pool.add(word);
                if (pool.size() > MAX_POOL) throw new VocabularyLimit();
                values.add(word);
            }
        }
        return values;
    }

    private static final class VocabularyLimit extends RuntimeException {}

    private static boolean inside(Instant time, ReviewInsights.Window window) {
        return !time.isBefore(window.from()) && time.isBefore(window.to());
    }

    private static Map<String, int[]> dailyWindows(ReviewInsights.Window window) {
        Map<String, int[]> result = new TreeMap<>();
        var date = window.from().atZone(ZONE).toLocalDate();
        while (date.atStartOfDay(ZONE).toInstant().isBefore(window.to())) {
            result.put(date.toString(), new int[2]);
            date = date.plusDays(1);
        }
        return result;
    }

    private static List<ReviewLexical.Daily> daily(ReviewInsights.Window scope, Map<String, int[]> counts, String selected) {
        List<ReviewLexical.Daily> result = new ArrayList<>();
        counts.forEach((date, count) -> {
            var day = java.time.LocalDate.parse(date);
            Instant start = day.atStartOfDay(ZONE).toInstant(), end = day.plusDays(1).atStartOfDay(ZONE).toInstant();
            result.add(new ReviewLexical.Daily(date, new ReviewInsights.Window(
                start.isBefore(scope.from()) ? scope.from() : start, end.isAfter(scope.to()) ? scope.to() : end),
                count[0], selected == null ? null : count[1], !start.isBefore(scope.from()) && !end.isAfter(scope.to())));
        });
        return result;
    }

    private static ReviewLexical.View unavailable(String state, long appId, int days, UUID snapshotId, String selected, String message) {
        return new ReviewLexical.View(state, appId, days, snapshotId, null, null, null, null,
            "UNAVAILABLE", METHOD, STOP_POLICY, true, 0, 0, false, null, false, null, "BASELINE_UNAVAILABLE",
            List.of(), selected, List.of(), LIMITATIONS, message);
    }
}
