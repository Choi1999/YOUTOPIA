package com.youtopia.reviews.activity;

import com.youtopia.api.ApiExceptionHandler;
import com.youtopia.steam.service.CcuRequestBudget;
import java.time.Clock;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.mockito.Mockito.mock;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class ReviewActivityControllerTest {
    @Test void acceptsAnyValidGameAndRejectsRepeatedUnexpectedOrMalformedScopeParameters() throws Exception {
        var service = new ReviewActivityService(false, mock(ReviewActivityRepository.class), Clock.systemUTC(),
            mock(CcuRequestBudget.class));
        var mvc = MockMvcBuilders.standaloneSetup(new ReviewActivityController(service))
            .setControllerAdvice(new ApiExceptionHandler()).build();
        for (String game : new String[] {"730", "427520"}) {
            mvc.perform(get("/api/v1/review-activity/games/" + game).param("days", "30"))
                .andExpect(status().isOk()).andExpect(header().string("Cache-Control", "no-store"))
                .andExpect(jsonPath("$.appId").value(Long.parseLong(game)))
                .andExpect(jsonPath("$.state").value("NOT_CONFIGURED"));
        }
        mvc.perform(get("/api/v1/review-activity/games/730").param("days", "7", "30"))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-activity/games/730").param("days", "07"))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-activity/games/730").param("asOf", "2026-09-01T00:00:00Z"))
            .andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-activity/games/0")).andExpect(status().isBadRequest());
    }
}
