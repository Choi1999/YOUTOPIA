package com.youtopia.market;

import com.youtopia.api.ApiExceptionHandler;
import java.util.List;
import org.junit.jupiter.api.*;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class MarketInsightControllerTest {
    final MarketInsightService service=mock(MarketInsightService.class);MockMvc mvc;
    @BeforeEach void setup(){mvc=MockMvcBuilders.standaloneSetup(new MarketInsightController(service)).setControllerAdvice(new ApiExceptionHandler()).build();}
    @Test void fixedRunAndDecimalValuesAreExposedWithoutCaching()throws Exception{
        var view=MarketInsightServiceTest.source("9007199254740993",false);
        when(service.view("recent",100,"9007199254740993",null)).thenReturn(view);
        mvc.perform(get("/api/v1/market-insights").param("profile","recent").param("tagId","100").param("runId","9007199254740993"))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("$.runId").value("9007199254740993"))
            .andExpect(jsonPath("$.metrics[0].value").value("40.5"));
    }
    @Test void unknownAndRepeatedParametersCannotReachTheDataService()throws Exception{
        mvc.perform(get("/api/v1/market-insights/scopes").param("refresh","true")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/market-insights").param("profile","recent","other").param("tagId","100")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/market-insights").param("profile","recent").param("tagId","100").param("sql","SELECT 1")).andExpect(status().isBadRequest());
        verifyNoInteractions(service);
    }
    @Test void noncanonicalTagAndAppIdentitiesAreRejected()throws Exception{
        for(String tag:List.of("0","01","-1","4294967296","1 OR true"))
            mvc.perform(get("/api/v1/market-insights").param("profile","recent").param("tagId",tag)).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/market-insights").param("profile","recent").param("tagId","100").param("appId","01")).andExpect(status().isBadRequest());
        verifyNoInteractions(service);
    }
    @Test void disabledCatalogIsAnExplicitStateAndNotAFabricatedEmptyScope()throws Exception{
        when(service.catalog()).thenReturn(new MarketInsights.Catalog("NOT_CONFIGURED",List.of(),"아직 설정되지 않음"));
        mvc.perform(get("/api/v1/market-insights/scopes")).andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(jsonPath("$.state").value("NOT_CONFIGURED")).andExpect(jsonPath("$.scopes").isEmpty());
    }
}
