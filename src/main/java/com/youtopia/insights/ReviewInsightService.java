package com.youtopia.insights;

import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.stereotype.Service;

@Service
public class ReviewInsightService {
    public static final int MAX_EVIDENCE = 6;
    public static final int MAX_QUOTE_CODEPOINTS = 800;
    public static final String AGGREGATION_POLICY = "unique-review-created-at-half-open-v2;independent-polarities-mixed-v1;literal-excerpts-v1;publication-activity-kst-source-coverage-v1;parent-review-polarity-union-v1";
    public static final String RETRIEVAL_POLICY = "bounded-korean-lexical-v1;all-source-statuses-v1;representative-metadata-v1;literal-codepoint-clips-v1";
    private static final int MAX_QUERY_CODEPOINTS = 400, MAX_QUERY_TOKENS = 24, MAX_SEARCH_TERMS = 48;
    private static final ZoneId ACTIVITY_ZONE = ZoneId.of("Asia/Seoul");
    private static final List<String> ACTIVITY_LIMITATIONS = List.of(
        "리뷰 수는 작성 시각(createdAt) 기준의 고유 리뷰 수입니다. 수집·수정·분석 시각을 새 리뷰 작성일로 사용하지 않습니다.",
        "현재 원천은 부분 수집 표본입니다. 표시된 건수와 날짜 범위가 Steam 전체 한국어 리뷰의 완전한 수집을 뜻하지 않습니다.",
        "이전 기간 전체가 보관 범위 밖이면 이전 건수는 미제공입니다. 미제공을 0건으로 바꾸지 않습니다.",
        "부분 수집 표본으로 전체 여론의 증감률을 확정하지 않으므로 변화량·변화율은 제공하지 않습니다.");
    private static final Pattern QUERY_TOKEN = Pattern.compile("[\\p{IsHangul}A-Za-z0-9]+");
    private static final Set<String> QUERY_STOP_WORDS = Set.of(
        "게임", "리뷰", "평가", "의견", "내용", "원문", "부분", "이유", "원인", "무엇", "무슨", "어떤", "어떻게",
        "관련", "대한", "대해서", "대해", "알려", "알려줘", "알려주세요", "설명", "설명해", "설명해줘", "설명해주세요",
        "해줘", "주세요", "정도", "종합", "분석", "확인", "요약", "정리", "생각", "유저", "사용자", "있나요", "있어",
        "있을까", "좋은", "좋아요", "좋다", "나쁜", "좋은가요", "후기", "이번", "다른", "여기", "사람", "대한평가");
    private static final List<String> QUERY_SUFFIXES = List.of("에대해서", "관련해서", "에대한", "관련된", "에관한",
        "에서는", "으로는", "이라면", "인가요", "은가요", "에게", "으로", "에서", "들과", "에는", "에도", "나요", "인가",
        "어요", "아요", "들은", "들이", "들을", "들", "은", "는", "이", "가", "을", "를", "의", "에", "와", "과", "도", "로", "만");
    /** Retrieval words only: these groups never create or filter model labels. */
    private static final List<List<String>> SEARCH_ALIASES = List.of(
        List.of("음악", "bgm", "브금", "배경음", "노래", "ost"),
        List.of("더빙", "성우", "목소리", "음성", "보이스", "voice", "dubbing"),
        List.of("효과음", "사운드이펙트", "sfx"),
        List.of("그래픽", "화질", "비주얼", "텍스처", "텍스쳐", "graphics", "visual"),
        List.of("그림체", "아트", "미술", "픽셀", "도트"),
        List.of("스토리", "서사", "줄거리", "이야기", "시나리오", "story", "narrative"),
        List.of("전투", "타격감", "combat"),
        List.of("난이도", "난도", "어렵", "어려운", "어려워", "쉬운", "쉬워", "쉽다", "쉽고", "difficulty"),
        List.of("매칭", "매치메이킹", "대기열", "matchmaking"),
        List.of("협동", "협력", "코옵", "co-op", "coop"),
        List.of("최적화", "프레임", "fps", "끊김", "버벅", "스터터", "렉", "stutter", "optimization"),
        List.of("로딩", "불러오", "loading", "로드시간"),
        List.of("튕김", "튕기", "강제종료", "충돌", "멈춤", "크래시", "crash"),
        List.of("세이브", "저장", "진행손실", "save"),
        List.of("ui", "메뉴", "인터페이스", "화면구성"),
        List.of("튜토리얼", "가이드", "규칙안내", "tutorial"),
        List.of("번역", "현지화", "한국어", "한글", "로컬라이징", "translation", "localization"),
        List.of("과금", "유료", "dlc", "가격", "비싸", "비싼", "가성비", "돈값", "결제"),
        List.of("노가다", "반복작업", "반복", "그라인드", "grind"),
        List.of("멀미", "어지럽", "어지러", "화면흔들림", "모션블러", "motionblur"),
        List.of("낚시", "fishing"),
        List.of("패드", "컨트롤러", "조이스틱", "gamepad", "controller"),
        List.of("진동", "햅틱", "haptic", "rumble"),
        List.of("모드", "모딩", "mod", "mods"),
        List.of("핵", "치트", "핵쟁이", "cheat", "hack"),
        List.of("vr", "가상현실", "브이알"));
    private static final Set<String> SINGLE_CHARACTER_TERMS = Set.of("렉", "핵");
    private static final List<String> RETRIEVAL_LIMITATIONS = List.of(
        "질문의 단어·표현과 제한된 한국어 동의어를 대조하는 검색입니다. 의미 검색이나 관련 원문의 완전한 탐색을 보장하지 않습니다.",
        "검색은 모델 성공·빈 예측·실패·보류와 관계없이 같은 게임·기간의 실제 본문을 대상으로 합니다.",
        "발췌는 최대 여섯 건의 일부 구간이며 전체 의견의 비율이나 검증된 모델 판단 근거를 뜻하지 않습니다.",
        "함께 표시되는 라벨은 실험 모델의 예측일 뿐 검색의 통과 조건이나 관측 사실의 근거로 사용하지 않습니다.");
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
        List<ReviewSnapshotRepository.Review> unique = uniqueReviews(snapshot);
        List<ReviewSnapshotRepository.Review> scoped = unique.stream()
            .filter(row -> !row.createdAt().isBefore(from) && row.createdAt().isBefore(to)).toList();
        int labeled = 0, empty = 0, failed = 0, abstained = 0, recommended = 0;
        Map<String, int[]> totals = new TreeMap<>();
        Map<String, int[]> parentTotals = new TreeMap<>();
        Map<String, String> parentNames = new TreeMap<>();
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
            Map<String, Integer> reviewParents = new TreeMap<>();
            reviewLeaves.forEach((leaf, polarities) -> {
                int[] count = totals.computeIfAbsent(leaf, ignored -> new int[3]);
                count[polarities == 1 ? 0 : polarities == 2 ? 1 : 2]++;
                String parent = leaf.substring(0, leaf.indexOf('.'));
                reviewParents.merge(parent, polarities, (a, b) -> a | b);
                parentNames.put(parent, FileReviewSnapshotRepository.leaves().get(leaf).category());
            });
            reviewParents.forEach((parent, polarities) -> {
                int[] count = parentTotals.computeIfAbsent(parent, ignored -> new int[3]);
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
        List<ReviewInsights.ParentAspect> parentAspects = new ArrayList<>();
        parentTotals.forEach((id, count) -> parentAspects.add(new ReviewInsights.ParentAspect(id, parentNames.get(id),
            count[0], count[1], count[2], count[0] + count[1] + count[2])));
        parentAspects.sort(Comparator.comparingInt(ReviewInsights.ParentAspect::uniqueReviews).reversed()
            .thenComparing(ReviewInsights.ParentAspect::parentId));
        List<ReviewInsights.Metric> metrics = metrics(counts, recommended, aspects);
        var activity = recentActivity(snapshot, unique, days);
        List<String> limits = new ArrayList<>(LIMITATIONS);
        if ("COMPLETE_FOR_QUERY".equals(snapshot.coverage())) limits.set(0,
            "수집 완전성은 이 게임·한국어·조회 조건·보관 범위에 한해 확인됐습니다. Steam 전체 이용자나 전체 시장을 대표하지 않습니다.");
        limits.addAll(activity.limitations());
        limits.add(switch (snapshot.selection()) {
            case "PROVIDED_KOREAN_LIMITED" -> "제공된 원문 묶음에 대한 분석입니다. 이번 조회가 Steam API를 새로 수집했다는 뜻은 아닙니다.";
            case "DATABASE_KOREAN_WINDOW" -> "DB에 보관된 한국어 리뷰를 작성일과 고정 조회 시각으로 선택했습니다. 완전성은 표시된 조회 범위와 조건에만 적용됩니다.";
            default -> "최근 한국어 리뷰를 제한된 범위에서 수집한 분석이며 수집 범위는 PARTIAL입니다.";
        });
        if (!from.equals(requested)) limits.add("요청 기간보다 확보된 원문 기간이 짧아 실제 확보 범위만 표시합니다.");
        String digest = FileReviewSnapshotRepository.sha256((snapshot.sha256() + "\n" + appId + "\n" + days
            + "\n" + from + "\n" + to + "\n" + snapshot.coverage() + "\n" + AGGREGATION_POLICY).getBytes(StandardCharsets.UTF_8));
        String state = scoped.isEmpty() ? "NO_DATA" : analyzed == 0 ? "NOT_ANALYZED" : "READY";
        return new ReviewInsights.View(state, appId, snapshot.gameName(), snapshot.id(), digest, days,
            snapshot.generatedAt(), window, snapshot.genres(), snapshot.language(), snapshot.qualityStatus(),
            snapshot.modelVersion(), snapshot.taxonomyVersion(), counts, aspects, metrics,
            excerpts(snapshot, scoped, aspects), limits, FileReviewSnapshotRepository.message(state), activity, parentAspects);
    }

    /** Question-specific literal source retrieval. No model, network, or database call. */
    public InsightContext.Retrieval retrieve(long appId, int days, UUID snapshotId, String query) {
        if (appId < 1 || appId > 4_294_967_295L || (days != 7 && days != 30))
            throw new IllegalArgumentException("Invalid insight scope");
        String question = query == null ? "" : query.strip();
        if (question.codePointCount(0, question.length()) > MAX_QUERY_CODEPOINTS
                || question.codePoints().anyMatch(c -> c == 0 || c >= 0xd800 && c <= 0xdfff))
            throw new IllegalArgumentException("Invalid retrieval query");
        boolean representative = question.isEmpty();
        String mode = representative ? "REPRESENTATIVE_SAMPLE" : "QUESTION_LEXICAL";
        List<String> limitations = new ArrayList<>(RETRIEVAL_LIMITATIONS);
        var selection = repository.select(appId, snapshotId);
        if (!selection.state().equals("READY")) {
            limitations.add(selection.message());
            return new InsightContext.Retrieval(selection.state(), RETRIEVAL_POLICY, mode, List.of(), limitations);
        }
        var snapshot = selection.snapshot();
        Instant to = snapshot.window().to(), requested = to.minusSeconds(days * 86400L);
        Instant from = requested.isBefore(snapshot.window().from()) ? snapshot.window().from() : requested;
        List<ReviewSnapshotRepository.Review> scoped = uniqueReviews(snapshot).stream()
            .filter(row -> !row.createdAt().isBefore(from) && row.createdAt().isBefore(to))
            .sorted(Comparator.comparing(ReviewSnapshotRepository.Review::createdAt).reversed()
                .thenComparing(ReviewSnapshotRepository.Review::reviewId)).toList();
        if (scoped.isEmpty()) return new InsightContext.Retrieval("NO_DATA", RETRIEVAL_POLICY, mode, List.of(), limitations);
        List<ReviewInsights.Evidence> found = new ArrayList<>();
        if (representative) {
            // Balance recorded Steam recommendation metadata when both groups exist.
            // This deliberately does not consult a model status, aspect or polarity.
            var up = scoped.stream().filter(ReviewSnapshotRepository.Review::votedUp).toList();
            var down = scoped.stream().filter(row -> !row.votedUp()).toList();
            boolean firstUp = scoped.getFirst().votedUp(); int upIndex = 0, downIndex = 0;
            while (found.size() < MAX_EVIDENCE && upIndex + downIndex < scoped.size()) {
                boolean selectUp = (found.size() % 2 == 0) == firstUp;
                if (selectUp && upIndex >= up.size()) selectUp = false;
                if (!selectUp && downIndex >= down.size()) selectUp = true;
                var review = selectUp ? up.get(upIndex++) : down.get(downIndex++);
                found.add(clip(snapshot, review, 0));
            }
            limitations.add("빈 질문은 Steam 추천 여부와 최근 작성 시각으로 고른 대표 발췌 표본입니다. 통계적 대표성이나 검색어 일치를 의미하지 않습니다.");
        } else {
            List<SearchTerm> terms = searchTerms(question);
            List<SearchHit> hits = new ArrayList<>();
            for (var review : scoped) {
                Folded body = fold(review.text()); int score = 0, anchor = -1, bestWeight = -1;
                for (var term : terms) {
                    int match = occurrence(body.text(), term.text());
                    if (match >= 0) {
                        score += term.weight();
                        int point = body.originalCodepoints()[match];
                        if (term.weight() > bestWeight || term.weight() == bestWeight && (anchor < 0 || point < anchor)) {
                            anchor = point; bestWeight = term.weight();
                        }
                    }
                }
                if (score > 0) hits.add(new SearchHit(review, score, anchor));
            }
            hits.sort(Comparator.comparingInt(SearchHit::score).reversed()
                .thenComparing(hit -> hit.review().createdAt(), Comparator.reverseOrder())
                .thenComparing(hit -> hit.review().reviewId()));
            for (var hit : hits.stream().limit(MAX_EVIDENCE).toList()) found.add(clip(snapshot, hit.review(), hit.anchor()));
            if (found.isEmpty()) limitations.add("질문과 일치하는 단어·표현을 찾지 못했습니다. 관련 의견이 실제로 없다는 뜻은 아닙니다.");
        }
        return new InsightContext.Retrieval(found.isEmpty() ? "NO_RELEVANT_EVIDENCE" : "READY",
            RETRIEVAL_POLICY, mode, found, limitations);
    }

    private record SearchTerm(String text, int weight) {}
    private record SearchHit(ReviewSnapshotRepository.Review review, int score, int anchor) {}
    private record Folded(String text, int[] originalCodepoints) {}
    private static List<SearchTerm> searchTerms(String question) {
        String normalized = fold(question).text(); Map<String, Integer> result = new LinkedHashMap<>();
        var tokens = QUERY_TOKEN.matcher(normalized); int seen = 0;
        while (tokens.find() && seen++ < MAX_QUERY_TOKENS) {
            String raw = tokens.group();
            if (QUERY_STOP_WORDS.contains(raw)) continue;
            String stem = raw;
            for (int step = 0; step < 2; step++) {
                if (isKnownTerm(stem)) break;
                String previous = stem;
                for (String suffix : QUERY_SUFFIXES) {
                    if (stem.endsWith(suffix) && stem.codePointCount(0, stem.length()) - suffix.length() >= 2) {
                        stem = stem.substring(0, stem.length() - suffix.length()); break;
                    }
                }
                if (previous.equals(stem)) break;
            }
            if (!QUERY_STOP_WORDS.contains(stem)) { addTerm(result, stem, 6); addTerm(result, raw, 5); }
        }
        for (var group : SEARCH_ALIASES) {
            if (group.stream().anyMatch(alias -> occurrence(normalized, alias) >= 0))
                for (String alias : group) addTerm(result, alias, 2);
        }
        return result.entrySet().stream().map(entry -> new SearchTerm(entry.getKey(), entry.getValue())).toList();
    }
    private static void addTerm(Map<String, Integer> terms, String value, int weight) {
        int count = value.codePointCount(0, value.length());
        if ((count >= 2 || SINGLE_CHARACTER_TERMS.contains(value)) && count <= 40
                && !QUERY_STOP_WORDS.contains(value) && (terms.size() < MAX_SEARCH_TERMS || terms.containsKey(value)))
            terms.merge(value, weight, Math::max);
    }
    private static boolean isKnownTerm(String value) {
        return QUERY_STOP_WORDS.contains(value) || SEARCH_ALIASES.stream().anyMatch(group -> group.contains(value));
    }
    private static int occurrence(String text, String term) {
        int start = 0;
        while (start < text.length()) {
            int index = text.indexOf(term, start); if (index < 0) return -1;
            int end = index + term.length();
            // "아쉬운/아쉬워" are not the easy-difficulty expressions "쉬운/쉬워".
            if (term.startsWith("쉬") && index > 0 && text.codePointBefore(index) == '아') {
                start = index + 1; continue;
            }
            boolean latin = term.codePoints().allMatch(c -> c >= 'a' && c <= 'z' || c == '-');
            boolean one = term.codePointCount(0, term.length()) == 1;
            boolean before = index == 0 || !(latin ? asciiLetter(text.charAt(index - 1))
                : one && Character.isLetterOrDigit(text.codePointBefore(index)));
            boolean after = !latin || end == text.length() || !asciiLetter(text.charAt(end));
            if (one && end < text.length() && Character.UnicodeScript.of(text.codePointAt(end)) == Character.UnicodeScript.HANGUL)
                after = "은는이가을를에와과도만으로때".indexOf(text.codePointAt(end)) >= 0;
            if ((!latin && !one || before) && after) return index;
            start = index + 1;
        }
        return -1;
    }
    private static boolean asciiLetter(char value) { return value >= 'a' && value <= 'z'; }
    /** Per-codepoint folding keeps an exact map back across case/NFKC expansions. */
    private static Folded fold(String text) {
        StringBuilder result = new StringBuilder(); int[] offsets = new int[Math.max(16, text.length() * 3)]; int size = 0, point = 0;
        for (int offset = 0; offset < text.length(); point++) {
            int value = text.codePointAt(offset); offset += Character.charCount(value);
            String folded = Normalizer.normalize(new String(Character.toChars(value)), Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
            result.append(folded);
            for (int i = 0; i < folded.length(); i++) {
                if (size == offsets.length) offsets = java.util.Arrays.copyOf(offsets, offsets.length * 2);
                offsets[size++] = point;
            }
        }
        return new Folded(result.toString(), java.util.Arrays.copyOf(offsets, size));
    }

    private static List<ReviewInsights.Metric> metrics(ReviewInsights.Counts counts, int recommended,
                                                       List<ReviewInsights.Aspect> aspects) {
        List<ReviewInsights.Metric> values = new ArrayList<>();
        add(values, "reviews.collected", "수집된 고유 리뷰", counts.collected(), counts.collected());
        add(values, "reviews.published.currentWindow", "작성일 기준 선택 범위의 수집 리뷰", counts.collected(), counts.collected());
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

    /** A changed review replaces the old revision; its publication time never becomes its edit time. */
    private static List<ReviewSnapshotRepository.Review> uniqueReviews(ReviewSnapshotRepository.Snapshot snapshot) {
        Map<String, ReviewSnapshotRepository.Review> result = new TreeMap<>();
        for (var review : snapshot.reviews()) {
            var previous = result.get(review.reviewId());
            if (previous == null) result.put(review.reviewId(), review);
            else {
                if (!previous.createdAt().equals(review.createdAt()))
                    throw new IllegalStateException("Conflicting review publication time");
                int revision = review.updatedAt().compareTo(previous.updatedAt());
                if (revision > 0) result.put(review.reviewId(), review);
                else if (revision == 0 && !review.equals(previous))
                    throw new IllegalStateException("Conflicting same-time review revision");
            }
        }
        return List.copyOf(result.values());
    }

    private static ReviewInsights.RecentActivity recentActivity(ReviewSnapshotRepository.Snapshot snapshot,
            List<ReviewSnapshotRepository.Review> reviews, int selectedDays) {
        var available = snapshot.window(); Instant to = available.to();
        boolean sourceComplete = "COMPLETE_FOR_QUERY".equals(snapshot.coverage());
        List<ReviewInsights.ReviewPeriodActivity> periods = new ArrayList<>();
        for (int days : List.of(7, 30)) {
            Instant currentFrom = to.minusSeconds(days * 86400L);
            Instant previousFrom = currentFrom.minusSeconds(days * 86400L);
            var current = new ReviewInsights.Window(currentFrom, to);
            var previous = new ReviewInsights.Window(previousFrom, currentFrom);
            boolean currentCovered = !currentFrom.isBefore(available.from());
            boolean previousCovered = !previousFrom.isBefore(available.from());
            long currentCount = publicationCount(reviews, later(currentFrom, available.from()), to);
            Long previousCount = previousCovered ? publicationCount(reviews, previousFrom, currentFrom) : null;
            String comparison = !currentCovered ? "CURRENT_WINDOW_PARTIAL"
                : !previousCovered ? "PREVIOUS_WINDOW_UNAVAILABLE" : !sourceComplete ? "PARTIAL_SOURCE"
                : previousCount == 0 ? "ZERO_BASELINE" : "READY";
            // Time coverage alone never upgrades a limited source into a complete query population.
            Long change = sourceComplete && currentCovered && previousCovered ? currentCount - previousCount : null;
            Double percent = change != null && previousCount > 0 ? change * 100.0 / previousCount : null;
            periods.add(new ReviewInsights.ReviewPeriodActivity(days, current, previous, currentCount,
                previousCount, currentCovered, previousCovered, comparison, change, percent));
        }
        Instant from = later(to.minusSeconds(selectedDays * 86400L), available.from());
        List<ReviewInsights.ReviewDailyActivity> daily = new ArrayList<>();
        LocalDate day = from.atZone(ACTIVITY_ZONE).toLocalDate();
        while (day.atStartOfDay(ACTIVITY_ZONE).toInstant().isBefore(to)) {
            Instant dayStart = day.atStartOfDay(ACTIVITY_ZONE).toInstant();
            Instant dayEnd = day.plusDays(1).atStartOfDay(ACTIVITY_ZONE).toInstant();
            Instant clippedFrom = later(dayStart, from), clippedTo = dayEnd.isBefore(to) ? dayEnd : to;
            if (clippedFrom.isBefore(clippedTo)) daily.add(new ReviewInsights.ReviewDailyActivity(day.toString(),
                new ReviewInsights.Window(clippedFrom, clippedTo), (int) publicationCount(reviews, clippedFrom, clippedTo),
                clippedFrom.equals(dayStart) && clippedTo.equals(dayEnd)));
            day = day.plusDays(1);
        }
        List<String> limits = new ArrayList<>(ACTIVITY_LIMITATIONS);
        if (sourceComplete) {
            limits.set(1, "수집 완전성은 이 게임·한국어·조회 조건·보관 범위에 한합니다. Steam 전체 시장이나 모든 이용자를 대표하지 않습니다.");
            limits.set(3, "전기 비교는 두 기간의 완전한 조회 범위를 확인한 경우에만 제공합니다. 이전 건수가 0이면 변화율은 미제공입니다.");
        }
        return new ReviewInsights.RecentActivity(sourceComplete ? "COMPLETE_FOR_QUERY" : "PARTIAL",
            "REVIEW_CREATED_AT", ACTIVITY_ZONE.getId(), to, available, periods, daily, limits);
    }
    private static Instant later(Instant one, Instant two) { return one.isBefore(two) ? two : one; }
    private static long publicationCount(List<ReviewSnapshotRepository.Review> reviews, Instant from, Instant to) {
        return reviews.stream().filter(row -> !row.createdAt().isBefore(from) && row.createdAt().isBefore(to)).count();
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
        return clip(snapshot, review, anchor);
    }
    private static ReviewInsights.Evidence clip(ReviewSnapshotRepository.Snapshot snapshot,
            ReviewSnapshotRepository.Review review, int anchor) {
        String text = review.text(); int total = text.codePointCount(0, text.length());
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
            null, null, null, new ReviewInsights.Counts(0, 0, 0, 0, 0, 0), List.of(), List.of(), List.of(), LIMITATIONS, message,
            new ReviewInsights.RecentActivity("UNAVAILABLE", "REVIEW_CREATED_AT", ACTIVITY_ZONE.getId(), null, null,
                List.of(), List.of(), ACTIVITY_LIMITATIONS));
    }
}
