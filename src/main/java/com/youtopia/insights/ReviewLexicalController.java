package com.youtopia.insights;

import com.youtopia.api.QueryParameters;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ReviewLexicalController {
    private final ReviewLexicalService service;
    public ReviewLexicalController(ReviewLexicalService service) { this.service = service; }

    @GetMapping("/api/v1/review-insights/games/{appId}/keywords")
    public ResponseEntity<ReviewLexical.View> view(@PathVariable long appId,
            @RequestParam(defaultValue = "7") int days, @RequestParam(required = false) String snapshotId,
            @RequestParam(required = false) String term, HttpServletRequest request) {
        QueryParameters.only(request, "days", "snapshotId", "term");
        if (request.getParameter("days") != null && !request.getParameter("days").matches("7|30"))
            throw new IllegalArgumentException("Invalid keyword days");
        var snapshot = snapshotId == null ? null : FileReviewSnapshotRepository.uuid(snapshotId);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.view(appId, days, snapshot, term));
    }
}
