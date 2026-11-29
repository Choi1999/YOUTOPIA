package com.youtopia.insights.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.chat.*;
import com.youtopia.insights.*;
import java.util.*;
import org.junit.jupiter.api.*;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class InsightChatServiceTest {
    private final ReviewInsightService insights=mock(ReviewInsightService.class);private final ChatBudget budget=mock(ChatBudget.class);
    private final ChatBudget.Lease lease=mock(ChatBudget.Lease.class);private final InsightChatProvider provider=mock(InsightChatProvider.class);
    private final ObjectMapper json=new ObjectMapper().findAndRegisterModules();private final UUID owner=UUID.randomUUID(),request=UUID.randomUUID();
    private InsightChatService service;
    @BeforeEach void setup(){service=new InsightChatService(insights,budget,provider,InsightChatFixtures.settings(),json);when(insights.view(570,7,InsightChatFixtures.SNAPSHOT)).thenReturn(InsightChatFixtures.view());when(budget.open()).thenReturn(lease);when(provider.answer(any())).thenReturn(InsightChatFixtures.result());}
    private InsightChatService.Answer answer(){return service.answer(owner,request,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,InsightQuestion.SUMMARY,null);}
    @Test void unavailableUnlabeledOrUnquotedViewsDoNotReserveOrCallProvider(){
        for(var view:List.of(InsightChatFixtures.state("NOT_ANALYZED",1,InsightChatFixtures.view().evidence()),InsightChatFixtures.state("READY",0,InsightChatFixtures.view().evidence()),InsightChatFixtures.state("READY",1,List.of()))){
            when(insights.view(anyLong(),anyInt(),any())).thenReturn(view);assertThatThrownBy(this::answer).isInstanceOf(AccountProblem.class).extracting("code").isEqualTo("INSIGHT_DATA_NOT_READY");
        }
        verifyNoInteractions(budget,provider);
    }
    @Test void staleContextAndInvalidCustomQuestionCannotReachBudget(){
        assertThatThrownBy(()->service.answer(owner,request,570,7,InsightChatFixtures.SNAPSHOT,"f".repeat(64),InsightQuestion.SUMMARY,null)).isInstanceOf(AccountProblem.class).extracting("code").isEqualTo("INSIGHT_CONTEXT_CHANGED");
        assertThatThrownBy(()->service.answer(owner,request,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,InsightQuestion.CUSTOM," ")).isInstanceOf(IllegalArgumentException.class);
        verifyNoInteractions(budget,provider);
    }
    @Test void customQuestionLimitCountsUnicodeCodepointsAndPreservesLiteralBindingText(){
        String text="😀".repeat(400);assertThat(InsightQuestion.CUSTOM.input(text)).isEqualTo(text);
        assertThatThrownBy(()->InsightQuestion.CUSTOM.input(text+"😀")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(()->InsightQuestion.CUSTOM.input("\uD800")).isInstanceOf(IllegalArgumentException.class);
        assertThat(InsightQuestion.CUSTOM.input(" 질문 ")).isEqualTo(" 질문 ");
    }
    @Test void successfulStructuredResponseHasServerOnlyQuotesAndSharedBudgetContext(){
        var answer=answer();assertThat(answer.basis()).isEqualTo("GAME_REVIEW_SNAPSHOT");assertThat(answer.evidence()).isEqualTo(InsightChatFixtures.view().evidence());
        assertThat(answer.metrics()).isEqualTo(InsightChatFixtures.view().metrics());assertThat(answer.replayed()).isFalse();
        assertThat(answer.limitations()).anyMatch(v->v.contains("미확정 가설")).anyMatch(v->v.contains("숙련도"));
        var binding=org.mockito.ArgumentCaptor.forClass(String.class);verify(lease).reserve(eq(request),eq(owner),eq(ChatQuestion.JOINT_SIGNALS),binding.capture());assertThat(binding.getValue()).matches("[0-9a-f]{64}");
        verify(provider).answer(argThat(c->c.view().snapshotId().equals(InsightChatFixtures.SNAPSHOT)&&c.aspects().size()<=12&&c.evidence().size()<=6));
        verify(lease).finish(eq(request),argThat(value->value.contains("causeCandidates")&&!value.contains("sourceUrl")),isNull());
    }
    @Test void cachedStructuredResponseIsValidatedAndDoesNotCallProviderAgain()throws Exception {
        when(lease.find(eq(request),eq(owner),eq(ChatQuestion.JOINT_SIGNALS),anyString())).thenReturn(new ChatBudget.Attempt(request,owner,ChatQuestion.JOINT_SIGNALS,1,"SUCCESS",json.writeValueAsString(InsightChatFixtures.result()),null,"a".repeat(64)));
        assertThat(answer().replayed()).isTrue();verifyNoInteractions(provider);verify(lease,never()).reserve(any(),any(),any(),anyString());
    }
    @Test void inventedReferenceNumericPollutionAndDirectCausalClaimAreRejected(){
        for(String text:List.of("관측치는 999입니다.","이것이 원인입니다.","https://example.invalid")){
            var result=InsightChatFixtures.result();when(provider.answer(any())).thenReturn(new InsightChatProvider.Result(text,result.observations(),result.interpretations(),result.causeCandidates(),result.recommendations(),result.limitations()));
            assertThatThrownBy(this::answer).isInstanceOf(ChatFailure.class);
        }
        var good=InsightChatFixtures.result();when(provider.answer(any())).thenReturn(new InsightChatProvider.Result(good.summary(),List.of(new InsightChatProvider.Point("합성 설명",List.of("invented"),List.of())),List.of(),List.of(),List.of(),List.of()));
        assertThatThrownBy(this::answer).isInstanceOf(ChatFailure.class);verify(lease,times(4)).finish(eq(request),isNull(),any(ChatFailure.class));
    }
    @Test void structurallyValidButOversizedAnswerCannotEnterSharedReceipt(){
        var point=new InsightChatProvider.Point("합성 설명 ".repeat(70),List.of("evidence-a"),List.of("aspect.SOUND.MUSIC_BGM.uniqueReviews"));
        var points=List.of(point,point,point);when(provider.answer(any())).thenReturn(new InsightChatProvider.Result("합성 ".repeat(220),points,points,points,points,List.of("한계 ".repeat(95),"한계 ".repeat(95),"한계 ".repeat(95),"한계 ".repeat(95),"한계 ".repeat(95))));
        assertThatThrownBy(this::answer).isInstanceOf(ChatFailure.class);verify(lease).finish(eq(request),isNull(),any(ChatFailure.class));
    }
    @Test void disabledSettingsDoNotReadSnapshotOrBudget(){
        var disabled=new InsightChatService(insights,budget,provider,new InsightChatSettings(false,"","gpt-6-luna"),json);
        assertThat(disabled.readiness(owner)).isEqualTo("MAINTENANCE");assertThatThrownBy(()->disabled.answer(owner,request,570,7,InsightChatFixtures.SNAPSHOT,InsightChatFixtures.DIGEST,InsightQuestion.SUMMARY,null)).isInstanceOf(ChatFailure.class);
        verifyNoInteractions(insights,budget,provider);assertThat(InsightChatFixtures.settings().toString()).doesNotContain(InsightChatFixtures.KEY);
    }
}
