package com.youtopia.insights;

import com.youtopia.api.QueryParameters;
import jakarta.servlet.http.HttpServletRequest;
import java.util.UUID;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ReviewInsightController {
    private final ReviewInsightService service;
    public ReviewInsightController(ReviewInsightService service) { this.service = service; }

    @GetMapping("/api/v1/review-insights/games")
    public ResponseEntity<ReviewInsights.GameList> games(HttpServletRequest request) {
        QueryParameters.only(request);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.games());
    }
    @GetMapping("/api/v1/review-insights/games/{appId}")
    public ResponseEntity<ReviewInsights.View> view(@PathVariable long appId, @RequestParam(defaultValue = "7") int days,
            @RequestParam(required = false) String snapshotId, HttpServletRequest request) {
        QueryParameters.only(request, "days", "snapshotId");
        if (request.getParameter("days") != null && !request.getParameter("days").matches("7|30"))
            throw new IllegalArgumentException("Invalid insight days");
        UUID snapshot = snapshotId == null ? null : FileReviewSnapshotRepository.uuid(snapshotId);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.view(appId, days, snapshot));
    }
}
