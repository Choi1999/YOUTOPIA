package com.youtopia.market.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.api.ApiExceptionHandler;
import com.youtopia.chat.ChatAccessPolicy;
import java.util.*;
import org.junit.jupiter.api.*;
import org.springframework.test.web.servlet.*;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class MarketChatControllerTest {
    private final MarketChatService service=mock(MarketChatService.class);private final ChatAccessPolicy access=mock(ChatAccessPolicy.class);
    private final UUID owner=UUID.randomUUID();private final ObjectMapper json=new ObjectMapper().findAndRegisterModules();private MockMvc http;
    @BeforeEach void setup(){when(access.require(any())).thenReturn(owner);when(service.readiness(owner)).thenReturn("READY");
        http=MockMvcBuilders.standaloneSetup(new MarketChatController(service,access)).setControllerAdvice(new ApiExceptionHandler()).build();}
    private Map<String,Object> context(){var values=new LinkedHashMap<String,Object>();values.put("profile",MarketChatFixtures.PROFILE);values.put("tagId",19);values.put("runId",MarketChatFixtures.RUN);values.put("contextDigest",MarketChatFixtures.DIGEST);values.put("questionId","SUMMARY");return values;}
    @Test void statusUsesSharedAdminAccessGateAndServerQuestionCatalog()throws Exception {
        http.perform(get("/api/v1/market-insights/chat/status")).andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("$.available").value(true)).andExpect(jsonPath("$.accessPolicy").value("ADMIN_MARKET_INSIGHTS"))
            .andExpect(jsonPath("$.maxCustomTextLength").value(400)).andExpect(jsonPath("$.questions.length()").value(4)).andExpect(jsonPath("$.questions[3].id").value("BENCHMARK"));
        verify(access).require(any());
    }
    @Test void freeContextNeedsNoProviderStatusAndKeepsLargeRunIdAsString()throws Exception {
        var v=MarketChatFixtures.view();var p=new MarketChatContracts.Prepared(v.profile(),v.tagId(),v.runId(),null,v.contextDigest(),"b".repeat(64),"SUMMARY",MarketQuestion.SUMMARY.text,true,"READY",MarketChatContracts.metrics(v),v.coverage(),v.window(),v.limitations());
        when(service.prepare(eq(owner),eq(v.profile()),eq(v.tagId()),eq(v.runId()),isNull(),eq(v.contextDigest()),eq(MarketQuestion.SUMMARY),isNull())).thenReturn(p);
        http.perform(post("/api/v1/market-insights/chat/context").contentType("application/json").content(json.writeValueAsString(context())))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store")).andExpect(jsonPath("$.answerable").value(true))
            .andExpect(jsonPath("$.runId").value("9007199254740993")).andExpect(jsonPath("$.metrics[0].value").isString());
        verify(service,never()).readiness(any());verify(access).require(any());
    }
    @Test void paidEndpointRejectsMissingPreparedDigestBeforeService()throws Exception {
        var body=context();body.put("requestId",UUID.randomUUID());
        http.perform(post("/api/v1/market-insights/chat/answers").contentType("application/json").content(json.writeValueAsString(body))).andExpect(status().isBadRequest());
        verify(service,never()).answer(any(),any(),anyString(),anyLong(),anyString(),any(),anyString(),anyString(),any(),any());
    }
    @Test void invalidUnknownQueryAndExpiredAccessCannotReachPaidOrFreeService()throws Exception {
        http.perform(get("/api/v1/market-insights/chat/status?model=client-model")).andExpect(status().isBadRequest());
        var body=context();body.put("tagId",0);
        http.perform(post("/api/v1/market-insights/chat/context").contentType("application/json").content(json.writeValueAsString(body))).andExpect(status().isBadRequest());
        when(access.require(any())).thenThrow(AccountProblem.invalid());
        http.perform(post("/api/v1/market-insights/chat/context").contentType("application/json").content(json.writeValueAsString(context()))).andExpect(status().isUnauthorized());
        verify(service,never()).prepare(any(),anyString(),anyLong(),anyString(),any(),anyString(),any(),any());
    }
}
