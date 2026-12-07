package com.youtopia.insights;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;
import static com.youtopia.insights.ReviewInsightTestFixtures.*;
import com.youtopia.api.ApiExceptionHandler;
import java.nio.file.Path;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class ReviewInsightControllerTest {
    @TempDir Path directory;
    @Test void jsonScopeIsNoStoreAndMalformedOrRepeatedQueriesCannotSelectOtherFiles() throws Exception {
        UUID id = UUID.randomUUID(); publish(directory, countedSnapshot(id, 570)); current(directory, 570, id);
        var mvc = MockMvcBuilders.standaloneSetup(new ReviewInsightController(new ReviewInsightService(new FileReviewSnapshotRepository(directory))))
            .setControllerAdvice(new ApiExceptionHandler()).build();
        mvc.perform(get("/api/v1/review-insights/games")).andExpect(status().isOk())
            .andExpect(header().string("Cache-Control", "no-store")).andExpect(jsonPath("$.games[0].appId").value(570));
        mvc.perform(get("/api/v1/review-insights/games/570").param("days", "7").param("snapshotId", id.toString()))
            .andExpect(status().isOk()).andExpect(content().contentTypeCompatibleWith("application/json"))
            .andExpect(jsonPath("$.counts.collected").value(6)).andExpect(jsonPath("$.state").value("READY"))
            .andExpect(jsonPath("$.parentAspects[0].parentId").value("SOUND"))
            .andExpect(jsonPath("$.parentAspects[0].uniqueReviews").value(3))
            .andExpect(jsonPath("$.parentAspects[0].mixed").value(1))
            .andExpect(jsonPath("$.aspects[0].leafId").value("SOUND.MUSIC_BGM"));
        mvc.perform(get("/api/v1/review-insights/games/570").param("days", "7", "30")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-insights/games/570").param("days", "07")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-insights/games/570").param("snapshotId", "../../private")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-insights/games/570").param("model", "client-choice")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-insights/games/0")).andExpect(status().isBadRequest());
    }
}
