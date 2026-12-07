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

class ReviewLexicalControllerTest {
    @TempDir Path directory;

    @Test void boundedKeywordContractIsNoStoreAndRejectsRepeatedUnknownOrMalformedParameters() throws Exception {
        UUID id = UUID.randomUUID();
        publish(directory, countedSnapshot(id, 570));
        current(directory, 570, id);
        var mvc = MockMvcBuilders.standaloneSetup(new ReviewLexicalController(
            new ReviewLexicalService(new FileReviewSnapshotRepository(directory))))
            .setControllerAdvice(new ApiExceptionHandler()).build();
        String path = "/api/v1/review-insights/games/570/keywords";
        mvc.perform(get(path).param("days", "7").param("snapshotId", id.toString()).param("term", "음악"))
            .andExpect(status().isOk()).andExpect(header().string("Cache-Control", "no-store"))
            .andExpect(jsonPath("$.state").value("READY"))
            .andExpect(jsonPath("$.currentReviews").value(6))
            .andExpect(jsonPath("$.modelIndependent").value(true))
            .andExpect(jsonPath("$.selectedTerm").value("음악"))
            .andExpect(jsonPath("$.sourceCoverage").value("PARTIAL"))
            .andExpect(jsonPath("$.terms[0].text").doesNotExist())
            .andExpect(jsonPath("$.terms[0].reviewId").doesNotExist());
        mvc.perform(get(path).param("days", "7", "30")).andExpect(status().isBadRequest());
        mvc.perform(get(path).param("days", "07")).andExpect(status().isBadRequest());
        mvc.perform(get(path).param("days", "31")).andExpect(status().isBadRequest());
        mvc.perform(get(path).param("snapshotId", "../../private")).andExpect(status().isBadRequest());
        mvc.perform(get(path).param("term", ".*")).andExpect(status().isBadRequest());
        mvc.perform(get(path).param("term", "음악", "조작")).andExpect(status().isBadRequest());
        mvc.perform(get(path).param("q", "음악")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/v1/review-insights/games/0/keywords")).andExpect(status().isBadRequest());
    }
}
