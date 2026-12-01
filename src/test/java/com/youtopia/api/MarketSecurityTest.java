package com.youtopia.api;

import com.youtopia.chat.ChatAccessPolicy;
import com.youtopia.market.MarketInsightController;
import com.youtopia.market.MarketInsightService;
import com.youtopia.market.MarketInsights;
import com.youtopia.market.chat.MarketChatController;
import com.youtopia.market.chat.MarketChatService;
import com.youtopia.market.chat.MarketQuestion;
import com.youtopia.security.SecurityConfiguration;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import static org.mockito.Mockito.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

/** Security filter chain proof, distinct from controller tests with mocked access. */
@WebMvcTest(controllers={MarketInsightController.class,MarketChatController.class},
    properties="youtopia.api.max-request-bytes=1024")
@Import({SecurityConfiguration.class,TraceFilter.class,RequestBodyLimitFilter.class})
class MarketSecurityTest {
    private static final UUID OWNER=UUID.fromString("11111111-1111-4111-8111-111111111111");
    private static final UUID REQUEST=UUID.fromString("22222222-2222-4222-8222-222222222222");
    private static final String DIGEST="a".repeat(64),ANSWER_DIGEST="b".repeat(64);
    private static final String CONTEXT="{\"profile\":\"synthetic-market\",\"tagId\":19,\"runId\":\"9001\",\"contextDigest\":\""+
        DIGEST+"\",\"questionId\":\"SUMMARY\"}";
    private static final String ANSWER="{\"requestId\":\""+REQUEST+"\",\"profile\":\"synthetic-market\",\"tagId\":19,"+
        "\"runId\":\"9001\",\"contextDigest\":\""+DIGEST+"\",\"answerContextDigest\":\""+ANSWER_DIGEST+"\",\"questionId\":\"SUMMARY\"}";

    @Autowired MockMvc mvc;
    @MockitoBean MarketInsightService market;
    @MockitoBean MarketChatService chat;
    @MockitoBean ChatAccessPolicy access;

    @Test void publicResultReadsReachOnlyTheAllowedControllersWithoutChatAccess()throws Exception {
        when(market.catalog()).thenReturn(new MarketInsights.Catalog("EMPTY",List.of(),"Synthetic empty results"));
        mvc.perform(get("/api/v1/market-insights/scopes"))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("state").value("EMPTY"));
        mvc.perform(get("/api/v1/market-insights?profile=synthetic-market&tagId=19&runId=9001&appId=570"))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"));
        verify(market).catalog();verify(market).view("synthetic-market",19,"9001",570L);
        verifyNoInteractions(chat,access);
    }

    @Test void administrativeIdentityMayBrowsePublicResultsWithoutEnteringChat()throws Exception {
        when(market.catalog()).thenReturn(new MarketInsights.Catalog("EMPTY",List.of(),"Synthetic empty results"));
        mvc.perform(get("/api/v1/market-insights/scopes").with(user("operator").roles("ADMIN")))
            .andExpect(status().isOk());
        verify(market).catalog();verifyNoInteractions(chat,access);
    }

    @Test void statusRemainsAdministrativeEvenThoughFactsArePublic()throws Exception {
        mvc.perform(get("/api/v1/market-insights/chat/status"))
            .andExpect(status().isUnauthorized()).andExpect(jsonPath("code").value("AUTHENTICATION_REQUIRED"));
        mvc.perform(get("/api/v1/market-insights/chat/status").with(user("member").roles("USER")))
            .andExpect(status().isForbidden()).andExpect(jsonPath("code").value("ACCESS_DENIED"));
        verifyNoInteractions(market,chat,access);
    }

    @Test void administratorCanReadStatusThroughTheActualSecurityChain()throws Exception {
        when(access.require(any())).thenReturn(OWNER);when(chat.readiness(OWNER)).thenReturn("MAINTENANCE");
        mvc.perform(get("/api/v1/market-insights/chat/status").with(user("operator").roles("ADMIN")))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("available").value(false)).andExpect(jsonPath("accessPolicy").value("ADMIN_MARKET_INSIGHTS"));
        verify(access).require(any());verify(chat).readiness(OWNER);verifyNoInteractions(market);
    }

    @ParameterizedTest(name="anonymousAndMemberCannotPrepareOrGenerateEvenWithCsrf [{index}] route={0}")
    @ValueSource(strings={"context","answers"})
    void anonymousAndMemberCannotPrepareOrGenerateEvenWithCsrf(String route)throws Exception {
        String body=route.equals("context")?CONTEXT:ANSWER;
        mvc.perform(post("/api/v1/market-insights/chat/"+route).with(csrf().asHeader())
            .contentType("application/json").content(body)).andExpect(status().isUnauthorized());
        mvc.perform(post("/api/v1/market-insights/chat/"+route).with(user("member").roles("USER")).with(csrf().asHeader())
            .contentType("application/json").content(body)).andExpect(status().isForbidden());
        verifyNoInteractions(market,chat,access);
    }

    @ParameterizedTest(name="administratorPostStillRequiresCsrf [{index}] route={0}")
    @ValueSource(strings={"context","answers"})
    void administratorPostStillRequiresCsrf(String route)throws Exception {
        mvc.perform(post("/api/v1/market-insights/chat/"+route).with(user("operator").roles("ADMIN"))
            .contentType("application/json").content(route.equals("context")?CONTEXT:ANSWER))
            .andExpect(status().isForbidden()).andExpect(jsonPath("code").value("CSRF_INVALID"));
        verifyNoInteractions(market,chat,access);
    }

    @Test void administratorWithCsrfCanPrepareTheSpecifiedFixedScope()throws Exception {
        when(access.require(any())).thenReturn(OWNER);
        mvc.perform(post("/api/v1/market-insights/chat/context").with(user("operator").roles("ADMIN"))
            .with(csrf().asHeader()).contentType("application/json").content(CONTEXT))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"));
        verify(access).require(any());
        verify(chat).prepare(OWNER,"synthetic-market",19,"9001",null,DIGEST,MarketQuestion.SUMMARY,null);
        verifyNoInteractions(market);verifyNoMoreInteractions(chat);
    }

    @Test void administratorWithCsrfReachesTheBoundAnswerServiceOnlyExplicitly()throws Exception {
        when(access.require(any())).thenReturn(OWNER);
        mvc.perform(post("/api/v1/market-insights/chat/answers").with(user("operator").roles("ADMIN"))
            .with(csrf().asHeader()).contentType("application/json").content(ANSWER))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"));
        verify(access).require(any());
        verify(chat).answer(OWNER,REQUEST,"synthetic-market",19,"9001",null,DIGEST,ANSWER_DIGEST,MarketQuestion.SUMMARY,null);
        verifyNoInteractions(market);verifyNoMoreInteractions(chat);
    }

    @ParameterizedTest(name="unknownRoutesAndWritesDoNotBecomePublicWithTheNewFeature [{index}] path={0}")
    @ValueSource(strings={"/api/v1/market-insights/refresh","/api/v1/market-insights/runs"})
    void unknownRoutesAndWritesDoNotBecomePublicWithTheNewFeature(String path)throws Exception {
        mvc.perform(get(path)).andExpect(status().isUnauthorized());
        mvc.perform(get(path).with(user("operator").roles("ADMIN"))).andExpect(status().isForbidden());
        mvc.perform(post(path).with(user("operator").roles("ADMIN")).with(csrf()))
            .andExpect(status().isForbidden());
        mvc.perform(post("/api/v1/market-insights").with(csrf())).andExpect(status().isUnauthorized());
        verifyNoInteractions(market,chat,access);
    }

    @Test void oversizedAuthenticatedContextIsRejectedBeforeTheControllerOrProviderPath()throws Exception {
        String body=CONTEXT.substring(0,CONTEXT.length()-1)+",\"text\":\""+"x".repeat(2048)+"\"}";
        mvc.perform(post("/api/v1/market-insights/chat/context").with(user("operator").roles("ADMIN"))
            .with(csrf().asHeader()).contentType("application/json").content(body))
            .andExpect(status().isPayloadTooLarge()).andExpect(jsonPath("code").value("REQUEST_TOO_LARGE"));
        verifyNoInteractions(market,chat,access);
    }
}
