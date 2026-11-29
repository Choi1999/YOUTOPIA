package com.youtopia.insights;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import org.springframework.stereotype.Service;

@Service
public class ReviewInsightService {
    public static final int MAX_EVIDENCE = 6;
    public static final int MAX_QUOTE_CODEPOINTS = 800;
    public static final String AGGREGATION_POLICY = "unique-review-created-at-half-open-v1;independent-polarities-mixed-v1;literal-excerpts-v1";
    private static final List<String> LIMITATIONS = List.of(
        "수집 범위는 PARTIAL(일부)입니다. 최근 또는 제공된 한국어 리뷰의 분석이며 게임 전체 이용자를 대표하지 않습니다.",
        "모델은 실험 단계(EXPERIMENTAL)입니다. 모델 예측은 사람 검수 정답이나 정확도 보장이 아닙니다.",
        "분석 완료 리뷰를 분모로 집계합니다. 한 리뷰가 여러 항목에 포함될 수 있어 항목별 합계는 고유 리뷰 수와 다릅니다.",
        "같은 항목의 긍정과 부정이 함께 예측되면 복합으로 표시하며 원래 두 라벨을 보존합니다.",
        "빈 예측은 사람이 확인한 내용 없음이 아닙니다. 실패와 보류는 분석 완료 수에 포함하지 않습니다.",
        "인용은 실제 원문의 일부이며, 모델이 판정 근거로 추출하거나 사람이 정확성을 검증한 구간은 아닙니다.",
        "난이도는 이용자층·숙련도·선호·선택 조건에 따른 체감 평가입니다. 플레이타임만으로 숙련도를 추정하거나 게임 간 절대 난도를 비교하지 않습니다.",
        "관측된 의견과 수치는 원인·매출 효과를 입증하지 않습니다. 원인 후보와 개선 제안은 추가 검토가 필요합니다.");
    private final ReviewSnapshotRepository repository;
    public ReviewInsightService(ReviewSnapshotRepository repository) { this.repository = repository; }
    public ReviewInsights.GameList games() { return repository.games(); }
    /** One bounded catalog read per existing game-list request, never one read per row. */
    public Set<Long> availableAppIds() {
        Set<Long> values = new HashSet<>();
        repository.games().games().forEach(game -> values.add(game.appId()));
        return Set.copyOf(values);
    }

    public ReviewInsights.View view(long appId, int days, UUID snapshotId) {
        if (appId < 1 || appId > 4_294_967_295L || (days != 7 && days != 30))
            throw new IllegalArgumentException("Invalid insight scope");
        var selection = repository.select(appId, snapshotId);
        if (!selection.state().equals("READY")) return unavailable(selection.state(), appId, days, snapshotId, selection.message());
        var snapshot = selection.snapshot();
        Instant to = snapshot.window().to(); Instant requested = to.minusSeconds(days * 86400L);
        Instant from = requested.isBefore(snapshot.window().from()) ? snapshot.window().from() : requested;
        var window = new ReviewInsights.Window(from, to);
        List<ReviewSnapshotRepository.Review> scoped = snapshot.reviews().stream()
            .filter(row -> !row.createdAt().isBefore(from) && row.createdAt().isBefore(to)).toList();
        int labeled = 0, empty = 0, failed = 0, abstained = 0, recommended = 0;
        Map<String, int[]> totals = new TreeMap<>();
        for (var review : scoped) {
            if (review.votedUp()) recommended++;
            switch (review.status()) {
                case "ANALYZED" -> labeled++;
                case "NO_ASPECT_PREDICTED" -> empty++;
                case "FAILED" -> failed++;
                case "ABSTAINED" -> abstained++;
                default -> throw new IllegalStateException("Repository returned unvalidated status");
            }
            Map<String, Integer> reviewLeaves = new TreeMap<>();
            for (String label : review.labels()) {
                int separator = label.indexOf("::");
                reviewLeaves.merge(label.substring(0, separator), label.endsWith("::긍정") ? 1 : 2, (a, b) -> a | b);
            }
            reviewLeaves.forEach((leaf, polarities) -> {
                int[] count = totals.computeIfAbsent(leaf, ignored -> new int[3]);
                count[polarities == 1 ? 0 : polarities == 2 ? 1 : 2]++;
            });
        }
        int analyzed = labeled + empty;
        var counts = new ReviewInsights.Counts(scoped.size(), analyzed, labeled, empty, failed, abstained);
        List<ReviewInsights.Aspect> aspects = new ArrayList<>();
        totals.forEach((id, count) -> {
            var leaf = FileReviewSnapshotRepository.leaves().get(id);
            aspects.add(new ReviewInsights.Aspect(id, leaf.label(), leaf.category(), count[0], count[1], count[2],
                count[0] + count[1] + count[2]));
        });
        aspects.sort(Comparator.comparingInt(ReviewInsights.Aspect::uniqueReviews).reversed().thenComparing(ReviewInsights.Aspect::leafId));
        List<ReviewInsights.Metric> metrics = metrics(counts, recommended, aspects);
        List<String> limits = new ArrayList<>(LIMITATIONS);
        limits.add(snapshot.selection().equals("PROVIDED_KOREAN_LIMITED")
            ? "제공된 원문 묶음에 대한 분석입니다. 이번 조회가 Steam API를 새로 수집했다는 뜻은 아닙니다."
            : "최근 한국어 리뷰를 제한된 범위에서 수집한 분석이며 수집 범위는 PARTIAL입니다.");
        if (!from.equals(requested)) limits.add("요청 기간보다 확보된 원문 기간이 짧아 실제 확보 범위만 표시합니다.");
        String digest = FileReviewSnapshotRepository.sha256((snapshot.sha256() + "\n" + appId + "\n" + days
            + "\n" + from + "\n" + to + "\n" + AGGREGATION_POLICY).getBytes(StandardCharsets.UTF_8));
        String state = scoped.isEmpty() ? "NO_DATA" : analyzed == 0 ? "NOT_ANALYZED" : "READY";
        return new ReviewInsights.View(state, appId, snapshot.gameName(), snapshot.id(), digest, days,
            snapshot.generatedAt(), window, snapshot.genres(), snapshot.language(), snapshot.qualityStatus(),
            snapshot.modelVersion(), snapshot.taxonomyVersion(), counts, aspects, metrics,
            excerpts(snapshot, scoped, aspects), limits, FileReviewSnapshotRepository.message(state));
    }

    private static List<ReviewInsights.Metric> metrics(ReviewInsights.Counts counts, int recommended,
                                                       List<ReviewInsights.Aspect> aspects) {
        List<ReviewInsights.Metric> values = new ArrayList<>();
        add(values, "reviews.collected", "수집된 고유 리뷰", counts.collected(), counts.collected());
        add(values, "reviews.analyzed", "모델 분석 완료", counts.analyzed(), counts.collected());
        add(values, "reviews.labeled", "항목 예측 리뷰", counts.labeled(), counts.collected());
        add(values, "reviews.noAspectPredicted", "모델 빈 예측", counts.noAspectPredicted(), counts.collected());
        add(values, "reviews.failed", "분석 실패", counts.failed(), counts.collected());
        add(values, "reviews.abstained", "분석 보류", counts.abstained(), counts.collected());
        add(values, "steam.recommended", "Steam 추천 리뷰", recommended, counts.collected());
        add(values, "steam.notRecommended", "Steam 비추천 리뷰", counts.collected() - recommended, counts.collected());
        for (var aspect : aspects) {
            String prefix = "aspect." + aspect.leafId() + ".";
            add(values, prefix + "positiveOnly", aspect.label() + " 긍정만", aspect.positiveOnly(), counts.analyzed());
            add(values, prefix + "negativeOnly", aspect.label() + " 부정만", aspect.negativeOnly(), counts.analyzed());
            add(values, prefix + "mixed", aspect.label() + " 복합", aspect.mixed(), counts.analyzed());
            add(values, prefix + "uniqueReviews", aspect.label() + " 고유 리뷰", aspect.uniqueReviews(), counts.analyzed());
        }
        return List.copyOf(values);
    }
    private static void add(List<ReviewInsights.Metric> values, String id, String label, long value, long denominator) {
        values.add(new ReviewInsights.Metric(id, label, value, "reviews", denominator));
    }

    private static List<ReviewInsights.Evidence> excerpts(ReviewSnapshotRepository.Snapshot snapshot,
            List<ReviewSnapshotRepository.Review> scoped, List<ReviewInsights.Aspect> aspects) {
        List<ReviewSnapshotRepository.Review> ordered = scoped.stream().filter(ReviewSnapshotRepository.Review::analyzed)
            .sorted(Comparator.comparing(ReviewSnapshotRepository.Review::createdAt).reversed()
                .thenComparing(ReviewSnapshotRepository.Review::reviewId)).toList();
        List<ReviewInsights.Evidence> evidence = new ArrayList<>(); Set<String> selected = new HashSet<>();
        for (var aspect : aspects) {
            for (var review : ordered) {
                if (selected.contains(review.reviewId()) || review.labels().stream().noneMatch(l -> l.startsWith(aspect.leafId() + "::"))) continue;
                selected.add(review.reviewId()); evidence.add(excerpt(snapshot, review, aspect.label())); break;
            }
            if (evidence.size() == MAX_EVIDENCE) break;
        }
        for (var review : ordered) {
            if (evidence.size() >= MAX_EVIDENCE) break;
            if (selected.add(review.reviewId())) evidence.add(excerpt(snapshot, review, ""));
        }
        return List.copyOf(evidence);
    }
    private static ReviewInsights.Evidence excerpt(ReviewSnapshotRepository.Snapshot snapshot,
            ReviewSnapshotRepository.Review review, String label) {
        String text = review.text(); int total = text.codePointCount(0, text.length()), anchor = 0;
        for (String term : label.split("[\\s·/()]+")) {
            if (term.length() < 2 || term.equals("세부") || term.equals("미상")) continue;
            int index = text.indexOf(term);
            if (index >= 0) { anchor = text.codePointCount(0, index); break; }
        }
        int start = Math.min(Math.max(0, anchor - 160), Math.max(0, total - MAX_QUOTE_CODEPOINTS));
        int end = Math.min(total, start + MAX_QUOTE_CODEPOINTS);
        String quote = text.substring(text.offsetByCodePoints(0, start), text.offsetByCodePoints(0, end));
        String id = "e-" + FileReviewSnapshotRepository.sha256((snapshot.sha256() + ":" + review.reviewId() + ":" + start + ":" + end)
            .getBytes(StandardCharsets.UTF_8)).substring(0, 24);
        return new ReviewInsights.Evidence(id, review.reviewId(), quote, start, end, review.textSha256(), review.createdAt(),
            review.labels(), "https://steamcommunity.com/app/" + snapshot.appId() + "/reviews/");
    }
    private static ReviewInsights.View unavailable(String state, long appId, int days, UUID id, String message) {
        return new ReviewInsights.View(state, appId, null, id, null, days, null, null, List.of(), "korean",
            null, null, null, new ReviewInsights.Counts(0, 0, 0, 0, 0, 0), List.of(), List.of(), List.of(), LIMITATIONS, message);
    }
}
