package com.youtopia.insights.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.chat.*;
import com.youtopia.insights.ReviewInsightService;
import com.youtopia.insights.InsightObservationService;
import com.youtopia.security.RedisKeyspace;
import java.nio.file.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.data.redis.core.*;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Actual durable file/CAS budget with in-memory Redis transport; not a live Redis acceptance test. */
class InsightChatBudgetTest {
    @TempDir Path root;private final ObjectMapper json=new ObjectMapper().findAndRegisterModules();private final AtomicReference<String> remote=new AtomicReference<>();
    private final AtomicLong now=new AtomicLong(1000);private ChatBudget budget;private ChatSettings common;private InsightChatService service;
    private final ReviewInsightService insights=mock(ReviewInsightService.class);private final InsightObservationService observations=mock(InsightObservationService.class);private final AtomicInteger calls=new AtomicInteger();private UUID owner;
    @BeforeEach void setup(){
        StringRedisTemplate redis=mock(StringRedisTemplate.class);ValueOperations<String,String> values=mock(ValueOperations.class);when(redis.opsForValue()).thenReturn(values);
        when(values.get(anyString())).thenAnswer(invocation->remote.get());when(values.setIfAbsent(anyString(),anyString())).thenAnswer(invocation->remote.compareAndSet(null,invocation.getArgument(1)));
        when(redis.execute(any(org.springframework.data.redis.core.script.RedisScript.class),anyList(),any(),any())).thenAnswer(invocation->{
            String before=invocation.getArgument(2),after=invocation.getArgument(3);synchronized(remote){if(!Objects.equals(remote.get(),before))return 0L;remote.set(after);return 1L;}
        });
        common=new ChatSettings("true","synthetic-global-key","gpt-6-luna",UUID.randomUUID().toString(),root.resolve("receipt.json").toString());
        Clock clock=new Clock(){public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId zone){return this;}public Instant instant(){return Instant.ofEpochSecond(now.get());}};
        budget=new ChatBudget(redis,json,new RedisKeyspace("youtopia:chat-test:insights"),common,clock);budget.initializeReviewedNewBudget();owner=UUID.randomUUID();
        when(insights.view(570,7,InsightChatFixtures.SNAPSHOT)).thenReturn(InsightChatFixtures.view());
        when(insights.retrieve(eq(570L),eq(7),eq(InsightChatFixtures.SNAPSHOT),anyString())).thenReturn(InsightChatFixtures.retrieval());
        when(observations.facts(any())).thenReturn(InsightChatFixtures.facts());
        service=new InsightChatService(insights,observations,budget,context->{calls.incrementAndGet();return InsightChatFixtures.result();},InsightChatFixtures.settings(),json);
    }
    private String prepared(InsightQuestion question,String custom){return service.prepare(owner,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,question,custom).answerContextDigest();}
    private InsightChatService.Answer ask(UUID request,String custom){var question=custom==null?InsightQuestion.SUMMARY:InsightQuestion.CUSTOM;return service.answer(owner,request,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,prepared(question,custom),question,custom);}
    @Test void contextualReplayIsDurableAndDifferentQuestionTextOwnerOrLegacyContextConflicts(){
        UUID request=UUID.randomUUID();assertThat(ask(request,"이 자료를 설명해줘").replayed()).isFalse();assertThat(ask(request,"이 자료를 설명해줘").replayed()).isTrue();assertThat(calls.get()).isEqualTo(1);
        assertThatThrownBy(()->ask(request,"이 자료를 다르게 설명해줘")).isInstanceOf(AccountProblem.class).extracting("code").isEqualTo("CHAT_REQUEST_CONFLICT");
        assertThatThrownBy(()->ask(request," 이 자료를 설명해줘")).isInstanceOf(AccountProblem.class).extracting("code").isEqualTo("CHAT_REQUEST_CONFLICT");
        var legacy=new ChatService(common,budget,question->"기존 소개");assertThatThrownBy(()->legacy.answer(owner,ChatQuestion.JOINT_SIGNALS,request)).isInstanceOf(AccountProblem.class);
        assertThatThrownBy(()->service.answer(UUID.randomUUID(),request,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,prepared(InsightQuestion.CUSTOM,"이 자료를 설명해줘"),InsightQuestion.CUSTOM,"이 자료를 설명해줘")).isInstanceOf(AccountProblem.class);
        assertThat(calls.get()).isEqualTo(1);assertThat(remote.get()).contains("contextSha256");
    }
    @Test void introductionAndInsightsShareSameTotalThirtyAndPerMinuteThreeLimits(){
        var intro=new ChatService(common,budget,question->"합성 소개");intro.answer(owner,ChatQuestion.CCU_BASICS,UUID.randomUUID());
        ask(UUID.randomUUID(),null);ask(UUID.randomUUID(),null);
        assertThatThrownBy(()->ask(UUID.randomUUID(),null)).isInstanceOf(AccountProblem.class).extracting("code").isEqualTo("CHAT_ADMIN_RATE_LIMIT");
        for(int n=3;n<30;n++){now.addAndGet(61);ask(UUID.randomUUID(),null);}
        now.addAndGet(61);assertThatThrownBy(()->ask(UUID.randomUUID(),null)).isInstanceOf(AccountProblem.class).extracting("code").isEqualTo("CHAT_TOTAL_LIMIT");
        assertThatThrownBy(()->intro.answer(owner,ChatQuestion.CCU_BASICS,UUID.randomUUID())).isInstanceOf(AccountProblem.class);assertThat(calls.get()).isEqualTo(29);
    }
    @Test void ambiguousInsightFailureLatchesSharedGateAndCannotAutoRetry(){
        var failing=new InsightChatService(insights,observations,budget,context->{calls.incrementAndGet();throw new ChatFailure("PROVIDER_TIMEOUT");},InsightChatFixtures.settings(),json);UUID request=UUID.randomUUID();
        for(int n=0;n<2;n++)assertThatThrownBy(()->failing.answer(owner,request,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,prepared(InsightQuestion.SUMMARY,null),InsightQuestion.SUMMARY,null)).isInstanceOf(ChatFailure.class);
        assertThat(service.readiness(owner)).isEqualTo("MAINTENANCE");assertThat(new ChatService(common,budget,question->"소개").readiness(owner)).isEqualTo("MAINTENANCE");
        assertThatThrownBy(()->ask(UUID.randomUUID(),null)).isInstanceOf(ChatFailure.class);assertThat(calls.get()).isEqualTo(1);assertThat(remote.get()).contains("AMBIGUOUS");
    }
    @Test void oldReceiptWithoutContextFieldKeepsExistingReplayAndNoBudgetReset()throws Exception {
        UUID request=UUID.randomUUID();var legacy=new ChatService(common,budget,question->"보존할 기존 소개");legacy.answer(owner,ChatQuestion.CCU_BASICS,request);
        var tree=json.readTree(remote.get());((com.fasterxml.jackson.databind.node.ObjectNode)tree.path("attempts").get(0)).remove("contextSha256");String old=json.writeValueAsString(tree);remote.set(old);Files.writeString(root.resolve("receipt.json"),old);
        assertThat(legacy.answer(owner,ChatQuestion.CCU_BASICS,request).text()).isEqualTo("보존할 기존 소개");
        now.addAndGet(61);ask(UUID.randomUUID(),null);assertThat(json.readTree(remote.get()).path("attempts")).hasSize(2);
        assertThatThrownBy(()->budget.initializeReviewedNewBudget()).isInstanceOf(ChatFailure.class);
    }
}
