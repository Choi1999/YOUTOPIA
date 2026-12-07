package com.youtopia.reviews.activity;

import com.youtopia.api.QueryParameters;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ReviewActivityController {
    private final ReviewActivityService service;
    public ReviewActivityController(ReviewActivityService service) { this.service = service; }

    @GetMapping("/api/v1/review-activity/games/{appId}")
    public ResponseEntity<ReviewActivity.View> view(@PathVariable long appId,
            @RequestParam(defaultValue = "7") int days, HttpServletRequest request) {
        QueryParameters.only(request, "days");
        String requestedDays = request.getParameter("days");
        if (requestedDays != null && !requestedDays.matches("7|30"))
            throw new IllegalArgumentException("Invalid review activity period");
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.view(appId, days));
    }
}
