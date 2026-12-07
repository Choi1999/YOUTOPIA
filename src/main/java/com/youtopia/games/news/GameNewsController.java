package com.youtopia.games.news;

import com.youtopia.api.QueryParameters;
import com.youtopia.games.GameQuery;
import com.youtopia.steam.service.CcuRequestBudget;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@ConditionalOnProperty(name = "youtopia.games.enabled", havingValue = "true")
public class GameNewsController {
    private final FileGameNewsService service;
    private final CcuRequestBudget budget;

    /** Kept for direct unit construction; absent budget always fails closed. */
    public GameNewsController(FileGameNewsService service) {
        this(service, null);
    }

    @Autowired
    public GameNewsController(FileGameNewsService service, CcuRequestBudget budget) {
        this.service = service;
        this.budget = budget;
    }

    @GetMapping("/api/v1/games/{gameId}/events")
    public ResponseEntity<GameNews.View> get(@PathVariable String gameId,
            @RequestParam(defaultValue = "30") int days, HttpServletRequest request) {
        QueryParameters.only(request, "days");
        String period = request.getParameter("days");
        if (days != 7 && days != 30 || period != null && !period.equals("7") && !period.equals("30")) {
            throw new IllegalArgumentException("Invalid period");
        }
        long appId = GameQuery.appId(gameId);
        if (budget == null) {
            throw new CcuRequestBudget.BudgetUnavailableException();
        }
        budget.acquire();
        GameNews.View view = service.view(appId, days);
        HttpStatus status = view.state().equals("SNAPSHOT_INVALID") || view.state().equals("SOURCE_UNAVAILABLE")
            ? HttpStatus.SERVICE_UNAVAILABLE : HttpStatus.OK;
        return ResponseEntity.status(status).cacheControl(CacheControl.noStore()).body(view);
    }
}
