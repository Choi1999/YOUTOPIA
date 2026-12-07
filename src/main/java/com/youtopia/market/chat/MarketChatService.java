package com.youtopia.market.chat;

import com.fasterxml.jackson.databind.MapperFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.youtopia.account.AccountProblem;
import com.youtopia.chat.ChatBudget;
import com.youtopia.chat.ChatFailure;
import com.youtopia.chat.ChatQuestion;
import com.youtopia.chat.PromptSafety;
import com.youtopia.market.MarketInsightService;
import com.youtopia.market.MarketInsights.Metric;
import com.youtopia.market.MarketInsights.View;
import com.youtopia.market.chat.MarketChatContracts.Answer;
import com.youtopia.market.chat.MarketChatContracts.Prepared;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

@Service
public class MarketChatService {
    private static final String POLICY = "market-insight-fixed-eda-run-v3";

    private record Selection(View view, Prepared prepared) {}

    private final MarketInsightService market;
    private final ChatBudget budget;
    private final MarketChatProvider provider;
    private final MarketChatSettings settings;
    private final ObjectMapper mapper;
    private final ObjectMapper canonicalMapper;

    public MarketChatService(
        MarketInsightService market,
        ChatBudget budget,
        MarketChatProvider provider,
        MarketChatSettings settings,
        ObjectMapper mapper
    ) {
        this.market = market;
        this.budget = budget;
        this.provider = provider;
        this.settings = settings;
        this.mapper = mapper;
        canonicalMapper = mapper.copy()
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

    /** Reading a fixed EDA run requires no provider configuration or paid-budget reservation. */
    public Prepared prepare(
        UUID owner, String profile, long tagId, String runId, Long appId,
        String contextDigest, MarketQuestion question, String text
    ) {
        if (owner == null) throw new IllegalArgumentException("Invalid market owner");
        return select(profile, tagId, runId, appId, contextDigest, question, text).prepared();
    }

    private Selection select(
        String profile, long tagId, String runId, Long appId,
        String contextDigest, MarketQuestion question, String text
    ) {
        if (profile == null || !profile.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
                || tagId < 1 || tagId > 4294967295L
                || runId == null || !runId.matches("[1-9][0-9]{0,18}")
                || appId != null && (appId < 1 || appId > 4294967295L)
                || contextDigest == null || !contextDigest.matches("[0-9a-f]{64}") || question == null) {
            throw new IllegalArgumentException("Invalid market context");
        }
        String questionText = question.input(text);
        View view = market.view(profile, tagId, runId, appId);
        if (view == null || !profile.equals(view.profile()) || tagId != view.tagId()
                || !runId.equals(view.runId()) || !Objects.equals(appId, view.selectedAppId())
                || !contextDigest.equals(view.contextDigest())) {
            throw AccountProblem.conflict("MARKET_CONTEXT_CHANGED");
        }
        if (view.window() == null || view.coverage() == null
                || view.comparisonState() == null || view.state() == null) {
            throw new ChatFailure("MARKET_CONTEXT_INVALID");
        }
        List<Metric> metrics = MarketChatContracts.metrics(view);
        if (metrics.isEmpty() || metrics.size() > 64
                || metrics.stream().map(Metric::id).distinct().count() != metrics.size()) {
            throw new ChatFailure("MARKET_CONTEXT_INVALID");
        }
        Set<String> availableMetrics = availableMetricIds(metrics);
        String reason = reason(view, question, availableMetrics);
        boolean answerable = reason.startsWith("READY");
        var limitations = new LinkedHashSet<String>(view.limitations());
        limitations.addAll(MarketChatGrounding.limitations(view));
        limitations.add("자료는 현재 태그 소속으로 묶은 관측 게임군이며 전체 Steam이나 태그 전체 시장의 대표성을 보장하지 않습니다.");
        limitations.add("대상·포함·제외 게임과 공통 관측 슬롯을 함께 해석합니다. 관측 충족률은 통계적 신뢰도가 아닙니다.");
        limitations.add("CCU는 동시 접속 관측 규모이며 매출·고유 이용자 수·구매 전환·유지율·이탈률이 아닙니다.");
        limitations.add("비교 전용 현재 평균은 이전 기간과 대응되는 슬롯만 사용해 현재 전체 관측 평균과 다를 수 있습니다.");
        if (view.comparisonState().equals("ZERO_BASELINE")) {
            limitations.add("비교 기준 규모가 영이므로 변화율은 미제공이며 절대 변화와 두 기간 관측값을 확인합니다.");
        }
        if (question == MarketQuestion.CUSTOM) {
            limitations.add("자유 질문은 제공된 통계의 설명 범위이며 리뷰 내용·가격·광고·업데이트 원인은 별도 자료가 필요합니다.");
        }
        var fields = new TreeMap<String, Object>();
        fields.put("policy", POLICY);
        fields.put("promptSafetyPolicy", PromptSafety.POLICY_ID);
        fields.put("profile", profile);
        fields.put("tagId", tagId);
        fields.put("runId", runId);
        fields.put("appId", appId);
        fields.put("contextDigest", contextDigest);
        fields.put("questionId", question.name());
        fields.put("questionText", questionText);
        fields.put("answerable", answerable);
        fields.put("reason", reason);
        fields.put("metrics", metrics);
        fields.put("coverage", view.coverage());
        fields.put("window", view.window());
        fields.put("limitations", List.copyOf(limitations));
        String answerDigest = hash(fields);
        return new Selection(view, new Prepared(
            profile, tagId, runId, appId, contextDigest, answerDigest, question.name(), questionText,
            answerable, reason, metrics, view.coverage(), view.window(), List.copyOf(limitations)
        ));
    }

    private static Set<String> availableMetricIds(List<Metric> metrics) {
        var availableMetrics = new HashSet<String>();
        for (var metric : metrics) {
            if (metric.id() == null || metric.id().isBlank() || metric.label() == null || metric.unit() == null
                    || !Set.of("AVAILABLE", "UNAVAILABLE").contains(metric.state())) {
                throw new ChatFailure("MARKET_CONTEXT_INVALID");
            }
            if (metric.state().equals("AVAILABLE")) {
                if (metric.value() == null || !metric.value().matches("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?")
                        || metric.value().length() > 128) {
                    throw new ChatFailure("MARKET_CONTEXT_INVALID");
                }
                try {
                    new BigDecimal(metric.value());
                } catch (NumberFormatException error) {
                    throw new ChatFailure("MARKET_CONTEXT_INVALID");
                }
                availableMetrics.add(metric.id());
            } else if (metric.value() != null) {
                throw new ChatFailure("MARKET_CONTEXT_INVALID");
            }
        }
        return availableMetrics;
    }

    private static String reason(View view, MarketQuestion question, Set<String> availableMetrics) {
        if (!"READY".equals(view.state()) || !availableMetrics.contains("ccu.meanTotal")) {
            return "MARKET_STATISTICS_UNAVAILABLE";
        }
        return switch (question) {
            case SUMMARY, CUSTOM -> "READY";
            case CONCENTRATION -> availableMetrics.containsAll(Set.of(
                "concentration.top1Percent", "concentration.top3Percent"
            )) ? "READY" : "CONCENTRATION_UNAVAILABLE";
            case GROWTH -> Set.of("READY", "ZERO_BASELINE").contains(view.comparisonState())
                && availableMetrics.containsAll(Set.of(
                    "comparison.currentMean", "comparison.previousMean", "comparison.changeAbsolute"
                )) ? view.comparisonState().equals("ZERO_BASELINE")
                    ? "READY_WITH_ZERO_BASELINE" : "READY"
                    : "COMPARISON_UNAVAILABLE";
            case BENCHMARK -> view.selectedGame() != null && availableMetrics.containsAll(Set.of(
                "selected.game.mean", "selected.game.cumulativePercentile"
            )) ? "READY" : "SELECTED_GAME_STATISTICS_UNAVAILABLE";
        };
    }

    public Answer answer(
        UUID owner, UUID request, String profile, long tagId, String runId, Long appId,
        String contextDigest, String answerDigest, MarketQuestion question, String text
    ) {
        if (owner == null || request == null || answerDigest == null || !answerDigest.matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("Invalid market request");
        }
        Selection selected = select(profile, tagId, runId, appId, contextDigest, question, text);
        Prepared prepared = selected.prepared();
        if (!answerDigest.equals(prepared.answerContextDigest())) {
            throw AccountProblem.conflict("MARKET_CONTEXT_CHANGED");
        }
        if (!prepared.answerable()) {
            throw new AccountProblem(HttpStatus.UNPROCESSABLE_ENTITY, "MARKET_FACTS_NOT_READY",
                "선택한 질문에 필요한 통계가 제공되지 않았습니다.");
        }
        if (!settings.configured()) throw new ChatFailure("CONFIGURATION");
        var context = new MarketChatProvider.Context(question, prepared.questionText(), selected.view(), prepared);
        OpenAiMarketChatProvider.validateInputBounds(context, mapper);
        String binding = hash(Map.of("purpose", POLICY, "prepared", prepared.answerContextDigest()));
        try (var lease = budget.open()) {
            var previous = lease.find(request, owner, ChatQuestion.JOINT_SIGNALS, binding);
            if (previous != null) {
                if (previous.state().equals("SUCCESS")) {
                    try {
                        var result = mapper.readValue(previous.answer(), MarketChatProvider.Result.class);
                        OpenAiMarketChatProvider.validate(result, context);
                        return response(request, question, true, context, result);
                    } catch (Exception error) {
                        throw new ChatFailure("BUDGET_STATE");
                    }
                }
                if (previous.failure() != null) throw new ChatFailure(previous.failure());
                throw AccountProblem.conflict("CHAT_REQUEST_IN_PROGRESS");
            }
            lease.reserve(request, owner, ChatQuestion.JOINT_SIGNALS, binding);
            MarketChatProvider.Result result;
            String encoded;
            try {
                result = provider.answer(context);
                OpenAiMarketChatProvider.validate(result, context);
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

    private String hash(Object value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(
                canonicalMapper.writeValueAsString(value).getBytes(StandardCharsets.UTF_8)
            ));
        } catch (Exception error) {
            throw new ChatFailure("MARKET_CONTEXT_INVALID");
        }
    }

    private static Answer response(
        UUID request, MarketQuestion question, boolean replay,
        MarketChatProvider.Context context, MarketChatProvider.Result result
    ) {
        Prepared prepared = context.prepared();
        var limitations = new LinkedHashSet<String>(prepared.limitations());
        limitations.addAll(result.limitations());
        limitations.add("지표 참조 검사는 해석의 의미적 정확성이나 원인·사업 효과를 입증하지 않습니다.");
        return new Answer(
            request, question, replay, MarketChatContracts.BASIS, prepared.profile(), prepared.tagId(),
            prepared.runId(), prepared.appId(), prepared.contextDigest(), prepared.answerContextDigest(),
            prepared.questionText(), result.summary(), result.observations(), result.interpretations(),
            result.causeCandidates(), result.recommendations(), prepared.metrics(), prepared.coverage(),
            prepared.window(), List.copyOf(limitations)
        );
    }
}
