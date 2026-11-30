package com.youtopia.insights.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.api.ApiExceptionHandler;
import com.youtopia.chat.ChatAccessPolicy;
import java.util.UUID;
import org.junit.jupiter.api.*;
import org.springframework.test.web.servlet.*;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class InsightChatControllerTest {
    private final InsightChatService service=mock(InsightChatService.class);private final ChatAccessPolicy access=mock(ChatAccessPolicy.class);
    private final UUID owner=UUID.randomUUID();private MockMvc http;
    @BeforeEach void setup(){when(access.require(any())).thenReturn(owner);when(service.readiness(owner)).thenReturn("READY");when(service.activityAvailable()).thenReturn(true);http=MockMvcBuilders.standaloneSetup(new InsightChatController(service,access)).setControllerAdvice(new ApiExceptionHandler()).build();}
    @Test void statusUsesExistingAccessGateAndExposesOnlyServerQuestions()throws Exception {
        http.perform(get("/api/v1/review-insights/chat/status")).andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("$.available").value(true)).andExpect(jsonPath("$.activityAvailable").value(true)).andExpect(jsonPath("$.accessPolicy").value("ADMIN_REVIEW_INSIGHTS")).andExpect(jsonPath("$.maxCustomTextLength").value(400)).andExpect(jsonPath("$.questions.length()").value(4)).andExpect(jsonPath("$.questions[2].id").value("IMPROVEMENTS")).andExpect(jsonPath("$.questions[3].id").value("REVIEW_ACTIVITY"));
        verify(access).require(any());
    }
    @Test void freeContextUsesSameAccessGateWithoutStatusOrProviderConfiguration()throws Exception {
        when(service.prepare(eq(owner),eq(570L),eq(7),eq(InsightChatFixtures.SNAPSHOT),eq(InsightChatFixtures.DIGEST),eq(InsightQuestion.SUMMARY),isNull())).thenReturn(InsightChatFixtures.prepared());
        http.perform(post("/api/v1/review-insights/chat/context").contentType("application/json").content(new ObjectMapper().writeValueAsString(java.util.Map.of("appId",570,"days",7,"snapshotId",InsightChatFixtures.SNAPSHOT,"contextDigest",InsightChatFixtures.DIGEST,"questionId","SUMMARY"))))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store")).andExpect(jsonPath("$.answerable").value(true)).andExpect(jsonPath("$.answerContextDigest").value("d".repeat(64)));
        verify(service,never()).readiness(any());verify(access).require(any());
    }
    @Test void paidAnswerRequiresPreparedDigestAndExpiredContextAccessIsDenied()throws Exception {
        String body=new ObjectMapper().writeValueAsString(java.util.Map.of("requestId",UUID.randomUUID(),"appId",570,"days",7,"snapshotId",InsightChatFixtures.SNAPSHOT,"contextDigest",InsightChatFixtures.DIGEST,"questionId","SUMMARY"));
        http.perform(post("/api/v1/review-insights/chat/answers").contentType("application/json").content(body)).andExpect(status().isBadRequest());
        when(access.require(any())).thenThrow(AccountProblem.invalid());
        http.perform(post("/api/v1/review-insights/chat/context").contentType("application/json").content(new ObjectMapper().writeValueAsString(java.util.Map.of("appId",570,"days",7,"snapshotId",InsightChatFixtures.SNAPSHOT,"contextDigest",InsightChatFixtures.DIGEST,"questionId","SUMMARY")))).andExpect(status().isUnauthorized());
        verify(service,never()).answer(any(),any(),anyLong(),anyInt(),any(),any(),any(),any(),any());
    }
    @Test void unknownQueryInvalidBodyAndExpiredAccessCannotCallProviderService()throws Exception {
        http.perform(get("/api/v1/review-insights/chat/status?model=client-model")).andExpect(status().isBadRequest());
        http.perform(post("/api/v1/review-insights/chat/answers").contentType("application/json").content("{\"appId\":0}")).andExpect(status().isBadRequest());
        when(access.require(any())).thenThrow(AccountProblem.invalid());
        http.perform(get("/api/v1/review-insights/chat/status")).andExpect(status().isUnauthorized());
        verify(service,never()).answer(any(),any(),anyLong(),anyInt(),any(),any(),any(),any(),any());
    }
}
