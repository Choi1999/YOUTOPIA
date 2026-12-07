package com.youtopia.reviews.activity;

import com.youtopia.api.TraceFilter;
import com.youtopia.security.SecurityConfiguration;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import static org.mockito.Mockito.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(controllers = ReviewActivityController.class)
@Import({SecurityConfiguration.class, TraceFilter.class})
class ReviewActivitySecurityTest {
    @Autowired MockMvc mvc;
    @MockitoBean ReviewActivityService service;

    @Test void anonymousReadsReachTheAggregateControllerWithoutOpeningWrites() throws Exception {
        mvc.perform(get("/api/v1/review-activity/games/730").param("days", "30"))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control", "no-store"));
        verify(service).view(730, 30);
    }

    @Test void newAggregatePathDoesNotPermitWritesOrChatEndpoints() throws Exception {
        mvc.perform(post("/api/v1/review-activity/games/730").with(csrf())).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/review-activity/chat/status")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/review-insights/chat/status")).andExpect(status().isUnauthorized());
        verifyNoInteractions(service);
    }
}
