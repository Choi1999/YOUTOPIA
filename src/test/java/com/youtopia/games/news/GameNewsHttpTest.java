package com.youtopia.games.news;

import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.youtopia.api.TraceFilter;
import com.youtopia.security.SecurityConfiguration;
import com.youtopia.steam.service.CcuRequestBudget;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

@WebMvcTest(controllers = GameNewsController.class, properties = "youtopia.games.enabled=true")
@Import({SecurityConfiguration.class, TraceFilter.class})
class GameNewsHttpTest {
    @Autowired MockMvc mvc;
    @MockitoBean FileGameNewsService service;
    @MockitoBean CcuRequestBudget budget;

    @Test void guestCanReadCachedSampleWithProvenanceAndNoStoreHeader() throws Exception {
        var date = FileGameNewsServiceTest.FETCHED;
        var event = new GameNews.Event("123", "합성 공식 공지", "https://store.steampowered.com/news/app/427520/view/123",
            date.minusSeconds(1), "짧은 합성 설명", "steam_community_announcements");
        var method = new GameNews.Method("STEAM_GET_NEWS_FOR_APP", "steam_community_announcements", 100, 3, 1, 1, 1, 0, "SHORT_PAGE");
        when(service.view(427520, 7)).thenReturn(new GameNews.View("READY", 427520, "steam:427520", 7, date,
            new GameNews.Window(date.minusSeconds(7 * 86400L), date), "BOUNDED_FEED_SAMPLE", List.of(event),
            method, List.of("전체 공지 이력이 아닙니다."), "확인한 공지입니다."));
        mvc.perform(get("/api/v1/games/steam:427520/events?days=7"))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control", "no-store"))
            .andExpect(jsonPath("state").value("READY")).andExpect(jsonPath("appId").value(427520))
            .andExpect(jsonPath("gameId").value("steam:427520"))
            .andExpect(jsonPath("asOf").value(date.toString()))
            .andExpect(jsonPath("sourceCoverage").value("BOUNDED_FEED_SAMPLE"))
            .andExpect(jsonPath("events[0].summary").value("짧은 합성 설명"))
            .andExpect(jsonPath("method.stopReason").value("SHORT_PAGE"));
        verify(budget, times(1)).acquire();
    }

    @Test void keylessUnconfiguredSourceAndInvalidSnapshotHaveDifferentHttpStates() throws Exception {
        when(service.view(427520, 30)).thenReturn(new GameNews.View("NOT_CONFIGURED", 427520, "steam:427520", 30,
            null, null, null, null, null, List.of(), "공지 자료 연결을 준비 중입니다."));
        mvc.perform(get("/api/v1/games/steam:427520/events"))
            .andExpect(status().isOk()).andExpect(jsonPath("state").value("NOT_CONFIGURED"))
            .andExpect(jsonPath("events").doesNotExist());
        when(service.view(427520, 30)).thenReturn(new GameNews.View("SNAPSHOT_INVALID", 427520, "steam:427520", 30,
            null, null, null, null, null, List.of(), "공지 자료를 검증하지 못했습니다."));
        mvc.perform(get("/api/v1/games/steam:427520/events"))
            .andExpect(status().isServiceUnavailable()).andExpect(header().string("Cache-Control", "no-store"))
            .andExpect(jsonPath("state").value("SNAPSHOT_INVALID"))
            .andExpect(jsonPath("events").doesNotExist());
    }

    @ParameterizedTest
    @ValueSource(strings = {"days=14", "days=", "days=7&days=30", "unknown=yes", "days=not-a-number", "days=07", "days=%2B7"})
    void invalidInputsNeverReadFiles(String query) throws Exception {
        mvc.perform(get("/api/v1/games/steam:427520/events?" + query))
            .andExpect(status().isBadRequest()).andExpect(jsonPath("code").value("INVALID_REQUEST"));
        verifyNoInteractions(service, budget);
    }

    @Test void exhaustedOrUnavailableBudgetNeverReadsTheSnapshot() throws Exception {
        doThrow(new CcuRequestBudget.BudgetExceededException(12)).when(budget).acquire();
        mvc.perform(get("/api/v1/games/steam:427520/events?days=7"))
            .andExpect(status().isTooManyRequests()).andExpect(header().string("Retry-After", "12"))
            .andExpect(jsonPath("code").value("RATE_LIMITED"));
        verifyNoInteractions(service);
        doThrow(new CcuRequestBudget.BudgetUnavailableException()).when(budget).acquire();
        mvc.perform(get("/api/v1/games/steam:427520/events?days=7"))
            .andExpect(status().isServiceUnavailable())
            .andExpect(jsonPath("code").value("REQUEST_BUDGET_UNAVAILABLE"));
        verifyNoInteractions(service);
    }

    @Test void invalidAppIdDoesNotConsumeBudgetOrReadFiles() throws Exception {
        mvc.perform(get("/api/v1/games/steam:0/events?days=7"))
            .andExpect(status().isBadRequest()).andExpect(jsonPath("code").value("INVALID_REQUEST"));
        verifyNoInteractions(service, budget);
    }
}
