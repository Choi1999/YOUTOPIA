package com.youtopia.insights.chat;

import com.fasterxml.jackson.databind.MapperFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.youtopia.account.AccountProblem;
import com.youtopia.chat.ChatBudget;
import com.youtopia.chat.ChatFailure;
import com.youtopia.chat.ChatQuestion;
import com.youtopia.chat.PromptSafety;
import com.youtopia.insights.InsightContext.ObservationFacts;
import com.youtopia.insights.InsightContext.Prepared;
import com.youtopia.insights.InsightContext.Retrieval;
import com.youtopia.insights.InsightContext.SourceFact;
import com.youtopia.insights.InsightObservationService;
import com.youtopia.insights.ReviewInsightService;
import com.youtopia.insights.ReviewInsights.Evidence;
import com.youtopia.insights.ReviewInsights.Metric;
import com.youtopia.insights.ReviewInsights.View;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

@Service
public class InsightChatService {
    private static final String CONTEXT_POLICY = "review-insight-grounding-context-v5-prompt-safety";

    public record Answer(
        UUID requestId,
        InsightQuestion questionId,
        boolean replayed,
        String basis,
        long appId,
        int days,
        UUID snapshotId,
        String contextDigest,
        String answerContextDigest,
        String retrievalPolicy,
        String retrievalMode,
        String summary,
        List<InsightChatProvider.Point> observations,
        List<InsightChatProvider.Point> interpretations,
        List<InsightChatProvider.Point> causeCandidates,
        List<InsightChatProvider.Point> recommendations,
        List<String> limitations,
        List<Evidence> evidence,
        List<Metric> metrics,
        List<SourceFact> sources
    ) {}

    private record Selection(View view, Prepared prepared) {}

    private final ReviewInsightService insights;
    private final InsightObservationService observations;
    private final ChatBudget budget;
    private final InsightChatProvider provider;
    private final InsightChatSettings settings;
    private final ObjectMapper mapper;
    private final ObjectMapper canonicalMapper;

    public InsightChatService(
        ReviewInsightService insights,
        InsightObservationService observations,
        ChatBudget budget,
        InsightChatProvider provider,
        InsightChatSettings settings,
        ObjectMapper mapper
    ) {
        this.insights = insights;
        this.observations = observations;
        this.budget = budget;
        this.provider = provider;
        this.settings = settings;
        this.mapper = mapper;
        this.canonicalMapper = mapper.copy()
            .enable(MapperFeature.SORT_PROPERTIES_ALPHABETICALLY)
            .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
    }

    public String readiness(UUID owner) {
        if (!settings.configured()) return "MAINTENANCE";
        try (var lease = budget.open()) {
            if (!lease.idle()) return "MAINTENANCE";
            if (lease.exhausted()) return "TOTAL_LIMIT";
            if (lease.rateLimited(owner)) return "ADMIN_RATE_LIMIT";
            return "READY";
        } catch (AccountProblem error) {
            return "BUSY";
        } catch (RuntimeException error) {
            return "MAINTENANCE";
        }
    }

    public boolean activityAvailable() {
        return settings.enabled();
    }

    /** Free preparation: authentication is checked by the controller; no key or budget is read here. */
    public Prepared prepare(
        UUID owner, long appId, int days, UUID snapshot,
        String contextDigest, InsightQuestion question, String text
    ) {
        if (owner == null) throw new IllegalArgumentException("Invalid insight owner");
        return select(appId, days, snapshot, contextDigest, question, text).prepared();
    }

    private Selection select(
        long appId, int days, UUID snapshot,
        String contextDigest, InsightQuestion question, String text
    ) {
        if (snapshot == null || question == null || appId < 1 || appId > 4294967295L
                || days != 7 && days != 30
                || contextDigest == null || !contextDigest.matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("Invalid insight context");
        }
        String questionText = question.input(text);
        View view = insights.view(appId, days, snapshot);
        boolean activityRequest = question.activityMetricRequest(questionText);
        boolean hasPublicationCount = InsightObservationService.supportsPublicationCount(view);
        // Classification failure/abstention must not hide an available source review from lexical retrieval.
        if ((!Set.of("READY", "NOT_ANALYZED").contains(view.state())
                || view.counts() == null || view.counts().collected() < 1)
                && !(activityRequest && hasPublicationCount
                    && "NO_DATA".equals(view.state()) && view.counts().collected() == 0)) {
            throw new AccountProblem(HttpStatus.SERVICE_UNAVAILABLE, "INSIGHT_DATA_NOT_READY",
                "선택한 범위의 리뷰 원문 자료를 사용할 수 없습니다.");
        }
        if (view.appId() != appId || view.days() != days
                || !snapshot.equals(view.snapshotId()) || !contextDigest.equals(view.contextDigest())) {
            throw AccountProblem.conflict("INSIGHT_CONTEXT_CHANGED");
        }
        Retrieval retrieved = activityRequest
            ? new Retrieval(
                hasPublicationCount ? "READY" : "NO_RELEVANT_EVIDENCE",
                "review-publication-metrics-v1", InsightQuestion.ACTIVITY_MODE, List.of(),
                List.of("작성일 기준 선택 범위의 수집 건수만 설명합니다. 이전 기간의 비교 수치가 없는 문맥에서는 증가·감소를 확정하지 않습니다.")
            )
            : insights.retrieve(appId, days, snapshot, question == InsightQuestion.CUSTOM ? questionText : "");
        if (!Set.of("READY", "NO_RELEVANT_EVIDENCE").contains(retrieved.state())) {
            throw new AccountProblem(HttpStatus.SERVICE_UNAVAILABLE, "INSIGHT_DATA_NOT_READY",
                "선택한 범위의 리뷰 검색 자료를 사용할 수 없습니다.");
        }
        if (retrieved.policy() == null || retrieved.policy().isBlank()
                || retrieved.mode() == null || retrieved.mode().isBlank()
                || retrieved.evidence().size() > 6
                || retrieved.state().equals("NO_RELEVANT_EVIDENCE") && !retrieved.evidence().isEmpty()) {
            throw new ChatFailure("INSIGHT_CONTEXT_INVALID");
        }
        retrieved = screen(retrieved);
        ObservationFacts facts = observations.facts(view);
        List<Metric> metrics = selectMetrics(view, facts, activityRequest);
        List<SourceFact> sources = selectSources(view, facts, activityRequest, metrics);
        var limitations = new LinkedHashSet<String>(view.limitations());
        limitations.addAll(retrieved.limitations());
        if (hasPublicationCount) limitations.addAll(view.recentActivity().limitations());
        sources.stream()
            .map(SourceFact::note)
            .filter(Objects::nonNull)
            .filter(note -> !note.isBlank())
            .forEach(limitations::add);
        limitations.add("분류 모델의 항목별 예측 건수는 실제 의견 분포의 사실 근거로 생성 모델에 전달하지 않습니다.");
        limitations.add("리뷰의 경험·평가는 작성자에게 귀속합니다. 원문에서 확인되지 않는 본인 경험·이용자 숙련도·객관적인 게임 난도를 추정하지 않습니다.");
        limitations.add("CCU 현재값과 기간 최고값만으로 지속적인 상승·하락이나 전주 대비 변화를 판단할 수 없습니다. 태그 시장 분석의 대응 기간 지표와 구분합니다.");
        boolean answerable = activityRequest
            ? hasPublicationCount && OpenAiInsightChatProvider.validPublicationSources(view, sources)
            : retrieved.state().equals("READY") && !retrieved.evidence().isEmpty();
        var fields = new TreeMap<String, Object>();
        fields.put("policy", CONTEXT_POLICY);
        fields.put("promptSafetyPolicy", PromptSafety.POLICY_ID);
        fields.put("appId", appId);
        fields.put("days", days);
        fields.put("snapshotId", snapshot.toString());
        fields.put("contextDigest", contextDigest);
        fields.put("questionId", question.name());
        fields.put("questionText", questionText);
        fields.put("retrievalState", retrieved.state());
        fields.put("retrievalPolicy", retrieved.policy());
        fields.put("retrievalMode", retrieved.mode());
        fields.put("answerable", answerable);
        fields.put("metrics", metrics);
        fields.put("evidence", retrieved.evidence());
        fields.put("sources", sources);
        fields.put("limitations", List.copyOf(limitations));
        String answerDigest;
        try {
            answerDigest = sha(canonicalMapper.writeValueAsString(fields));
        } catch (Exception error) {
            throw new ChatFailure("INSIGHT_CONTEXT_INVALID");
        }
        return new Selection(view, new Prepared(
            appId, days, snapshot, contextDigest, answerDigest, question.name(), questionText,
            retrieved.policy(), retrieved.mode(), answerable, metrics, retrieved.evidence(),
            sources, List.copyOf(limitations)
        ));
    }

    private static Retrieval screen(Retrieval retrieved) {
        List<Evidence> evidence = retrieved.evidence().stream()
            .filter(item -> !PromptSafety.isSuspiciousSource(item.quote()))
            .toList();
        if (evidence.size() == retrieved.evidence().size()) return retrieved;
        var limitations = new LinkedHashSet<String>(retrieved.limitations());
        limitations.add("자동 응답의 지시를 바꾸려는 내용이 포함된 일부 원문은 답변 근거에서 제외했습니다. 원문 기록과 수집 건수는 유지됩니다.");
        return new Retrieval(
            evidence.isEmpty() ? "NO_RELEVANT_EVIDENCE" : retrieved.state(),
            retrieved.policy(), retrieved.mode(), evidence, List.copyOf(limitations)
        );
    }

    private static List<Metric> selectMetrics(View view, ObservationFacts facts, boolean activityRequest) {
        var allMetrics = new ArrayList<Metric>(view.metrics().stream()
            .filter(metric -> !metric.id().startsWith("aspect."))
            .toList());
        allMetrics.addAll(facts.metrics());
        var metrics = allMetrics.stream()
            .filter(metric -> !activityRequest || InsightObservationService.PUBLICATION_METRIC.equals(metric.id()))
            .sorted(Comparator.comparing(Metric::id))
            .toList();
        if (metrics.size() > 64 || metrics.stream().anyMatch(metric -> metric.id().startsWith("aspect."))
                || metrics.stream().map(Metric::id).distinct().count() != metrics.size()) {
            throw new ChatFailure("INSIGHT_CONTEXT_INVALID");
        }
        return metrics;
    }

    private static List<SourceFact> selectSources(
        View view, ObservationFacts facts, boolean activityRequest, List<Metric> metrics
    ) {
        var allSources = new ArrayList<SourceFact>(facts.sources());
        allSources.add(new SourceFact(
            "STEAM_REVIEW_SNAPSHOT", view.state(), view.window().from(), view.window().to(), null,
            "SNAPSHOT_SCOPED_DISTINCT_REVIEWS_BY_CREATED_AT",
            view.metrics().stream()
                .map(Metric::id)
                .filter(id -> !id.startsWith("aspect."))
                .sorted()
                .toList(),
            "리뷰 처리 상태와 Steam 추천 메타데이터의 실제 기록입니다. 실제 수집 시각은 이 문맥에서 미상이며 스냅샷 생성 시각을 관측 시각으로 사용하지 않습니다. 항목 예측·빈 예측은 사람이 검수한 의견이나 정확도 측정이 아닙니다. 다른 플랫폼 관측과 모집단이 다릅니다."
        ));
        var sources = allSources.stream()
            .filter(source -> !activityRequest || InsightObservationService.PUBLICATION_SOURCE.equals(source.source()))
            .map(source -> new SourceFact(
                source.source(), source.state(), source.from(), source.to(), source.observedAt(), source.population(),
                source.metricIds().stream().sorted().toList(), source.note()
            ))
            .sorted(Comparator.comparing(SourceFact::source))
            .toList();
        var metricIds = new HashSet<String>();
        metrics.forEach(metric -> metricIds.add(metric.id()));
        if (sources.size() > 8 || sources.stream().map(SourceFact::source).distinct().count() != sources.size()
                || sources.stream().anyMatch(source -> !metricIds.containsAll(source.metricIds()))) {
            throw new ChatFailure("INSIGHT_CONTEXT_INVALID");
        }
        return sources;
    }

    public Answer answer(
        UUID owner, UUID request, long appId, int days, UUID snapshot,
        String contextDigest, String answerDigest, InsightQuestion question, String text
    ) {
        if (request == null || owner == null || answerDigest == null || !answerDigest.matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("Invalid insight request");
        }
        Selection selected = select(appId, days, snapshot, contextDigest, question, text);
        Prepared prepared = selected.prepared();
        if (!answerDigest.equals(prepared.answerContextDigest())) {
            throw AccountProblem.conflict("INSIGHT_CONTEXT_CHANGED");
        }
        if (!prepared.answerable()) {
            throw new AccountProblem(HttpStatus.UNPROCESSABLE_ENTITY, "INSIGHT_EVIDENCE_NOT_FOUND",
                "질문과 관련된 원문을 찾지 못했습니다. 질문을 바꾸어 확인해 주세요.");
        }
        var context = new InsightChatProvider.Context(question, prepared.questionText(), selected.view(), prepared);
        OpenAiInsightChatProvider.validateInputBounds(context, mapper);
        // A source count does not require generated interpretation. Fixed server prose cannot invent a trend or sentiment.
        if (InsightQuestion.ACTIVITY_MODE.equals(prepared.retrievalMode())) {
            if (!settings.enabled()) throw new ChatFailure("CONFIGURATION");
            var result = new InsightChatProvider.Result(
                "선택한 범위의 수집 리뷰 작성 건수를 확인했습니다.",
                List.of(new InsightChatProvider.Point(
                    "리뷰 작성 시각을 기준으로 집계한 수집 건수입니다. 분류 실패와 보류도 포함합니다.",
                    List.of(), List.of(InsightObservationService.PUBLICATION_METRIC)
                )),
                List.of(), List.of(), List.of(),
                List.of("현재 작성 건수만으로 증가나 감소를 판단할 수 없습니다. 이전 기간의 비교 지표가 필요합니다.")
            );
            OpenAiInsightChatProvider.validate(result, context);
            return response(request, question, false, context, result);
        }
        if (!settings.configured()) throw new ChatFailure("CONFIGURATION");
        String binding = binding(appId, days, snapshot, contextDigest, answerDigest, question, prepared.questionText());
        try (var lease = budget.open()) {
            var previous = lease.find(request, owner, ChatQuestion.JOINT_SIGNALS, binding);
            if (previous != null) {
                if (previous.state().equals("SUCCESS")) {
                    try {
                        var result = mapper.readValue(previous.answer(), InsightChatProvider.Result.class);
                        OpenAiInsightChatProvider.validate(result, context);
                        return response(request, question, true, context, result);
                    } catch (Exception error) {
                        throw new ChatFailure("BUDGET_STATE");
                    }
                }
                if (previous.failure() != null) throw new ChatFailure(previous.failure());
                throw AccountProblem.conflict("CHAT_REQUEST_IN_PROGRESS");
            }
            lease.reserve(request, owner, ChatQuestion.JOINT_SIGNALS, binding);
            InsightChatProvider.Result result;
            String encoded;
            try {
                result = provider.answer(context);
                OpenAiInsightChatProvider.validate(result, context);
                encoded = mapper.writeValueAsString(result);
                if (encoded.length() > 8000 || encoded.contains(settings.key)) {
                    throw new ChatFailure("PROVIDER_RESPONSE");
                }
            } catch (ChatFailure error) {
                lease.finish(request, null, error);
                throw error;
            } catch (Exception error) {
                var failure = new ChatFailure("PROVIDER_RESPONSE");
                lease.finish(request, null, failure);
                throw failure;
            }
            lease.finish(request, encoded, null);
            return response(request, question, false, context, result);
        }
    }

    private String binding(
        long appId, int days, UUID snapshot, String contextDigest,
        String answerDigest, InsightQuestion question, String text
    ) {
        try {
            var fields = new TreeMap<String, Object>();
            fields.put("purpose", CONTEXT_POLICY);
            fields.put("appId", appId);
            fields.put("days", days);
            fields.put("snapshotId", snapshot.toString());
            fields.put("contextDigest", contextDigest);
            fields.put("answerContextDigest", answerDigest);
            fields.put("questionId", question.name());
            fields.put("textSha256", sha(text));
            return sha(canonicalMapper.writeValueAsString(fields));
        } catch (Exception error) {
            throw new IllegalArgumentException("Invalid insight binding");
        }
    }

    private static String sha(String value) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
    }

    private Answer response(
        UUID request, InsightQuestion question, boolean replay,
        InsightChatProvider.Context context, InsightChatProvider.Result result
    ) {
        var prepared = context.prepared();
        var limitations = new LinkedHashSet<String>(prepared.limitations());
        limitations.addAll(result.limitations());
        limitations.add("선택 기간은 스냅샷 관측 종료 시각 기준이며 현재 날짜 기준의 최신 기간과 다를 수 있습니다.");
        if (!InsightQuestion.ACTIVITY_MODE.equals(prepared.retrievalMode())) {
            limitations.add("원인 후보는 미확정 가설이며 개선안은 검토 제안입니다. 집계만으로 인과관계를 확정하지 않습니다.");
            limitations.add("원문 발췌는 검증된 모델 판단 근거 구간이 아닙니다. 근거 ID 검사가 해석의 의미적 정확성까지 보장하지 않습니다.");
            limitations.add("난이도는 이용자층·숙련도·선호에 따라 달라지는 체감 평가입니다. 플레이타임으로 숙련도를 추정하지 않습니다.");
        }
        return new Answer(
            request, question, replay, "GAME_REVIEW_SNAPSHOT", prepared.appId(), prepared.days(),
            prepared.snapshotId(), prepared.contextDigest(), prepared.answerContextDigest(), prepared.retrievalPolicy(),
            prepared.retrievalMode(), result.summary(), result.observations(), result.interpretations(),
            result.causeCandidates(), result.recommendations(), List.copyOf(limitations),
            prepared.evidence(), prepared.metrics(), prepared.sources()
        );
    }
}
