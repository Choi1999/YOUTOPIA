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
    @BeforeEach void setup(){when(access.require(any())).thenReturn(owner);when(service.readiness(owner)).thenReturn("READY");http=MockMvcBuilders.standaloneSetup(new InsightChatController(service,access)).setControllerAdvice(new ApiExceptionHandler()).build();}
    @Test void statusUsesExistingAccessGateAndExposesOnlyServerQuestions()throws Exception {
        http.perform(get("/api/v1/review-insights/chat/status")).andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("$.available").value(true)).andExpect(jsonPath("$.accessPolicy").value("ADMIN_REVIEW_INSIGHTS")).andExpect(jsonPath("$.maxCustomTextLength").value(400)).andExpect(jsonPath("$.questions.length()").value(3)).andExpect(jsonPath("$.questions[2].id").value("IMPROVEMENTS"));
        verify(access).require(any());
    }
    @Test void unknownQueryInvalidBodyAndExpiredAccessCannotCallProviderService()throws Exception {
        http.perform(get("/api/v1/review-insights/chat/status?model=client-model")).andExpect(status().isBadRequest());
        http.perform(post("/api/v1/review-insights/chat/answers").contentType("application/json").content("{\"appId\":0}")).andExpect(status().isBadRequest());
        when(access.require(any())).thenThrow(AccountProblem.invalid());
        http.perform(get("/api/v1/review-insights/chat/status")).andExpect(status().isUnauthorized());
        verify(service,never()).answer(any(),any(),anyLong(),anyInt(),any(),any(),any(),any());
    }
}
