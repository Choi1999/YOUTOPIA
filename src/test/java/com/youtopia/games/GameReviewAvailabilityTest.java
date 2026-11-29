package com.youtopia.games;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.insights.ReviewInsightService;
import com.youtopia.steam.service.CcuRequestBudget;
import com.youtopia.steam.service.CcuService;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

class GameReviewAvailabilityTest {
    private final Instant now = Instant.parse("2026-11-30T00:00:00Z");
    private final GameRepository repository = mock(GameRepository.class);
    private final CcuRequestBudget budget = mock(CcuRequestBudget.class);
    private final CcuService ccu = mock(CcuService.class);
    private final ReviewInsightService insights = mock(ReviewInsightService.class);
    private final GameQuery query = new GameQuery("",0,20,"name","ASC","ALL","ALL",30);
    private GameRepository.Row row(long id) {
        return new GameRepository.Row(id,"Synthetic "+id,"[]",null,"korean",now,true,null,null,null,null);
    }
    private GameService service() {
        return new GameService(repository,Clock.fixed(now,ZoneOffset.UTC),budget,ccu,new ObjectMapper(),
            mock(GameClassifications.class),mock(GameSteamTags.class),insights);
    }
    @Test void publishedReviewAvailabilityIsIndependentOfCcuAndReadOnceForWholePage() {
        when(repository.count(query,now)).thenReturn(2L);
        when(repository.find(query,now)).thenReturn(List.of(row(570),row(730)));
        when(insights.availableAppIds()).thenReturn(Set.of(570L));
        var games=service().list(query).content();
        assertThat(games.getFirst().reviewAvailability()).isEqualTo("AVAILABLE");
        assertThat(games.getFirst().analysisAvailability()).isEqualTo("AVAILABLE");
        assertThat(games.getFirst().currentCcu().availability()).isEqualTo("EMPTY");
        assertThat(games.get(1).reviewAvailability()).isEqualTo("UNAVAILABLE");
        assertThat(games.get(1).analysisAvailability()).isEqualTo("UNAVAILABLE");
        assertThat(games).allMatch(g->g.gameEventAvailability().equals("UNAVAILABLE"));
        verify(insights,times(1)).availableAppIds();
    }
    @Test void detailUsesTheSamePublishedSourceAndMissingSourceDoesNotClaimAnalysis() {
        when(repository.detail(570L,now)).thenReturn(row(570));
        when(insights.availableAppIds()).thenReturn(Set.of(570L));
        assertThat(service().detail("steam:570").game().analysisAvailability()).isEqualTo("AVAILABLE");
        when(insights.availableAppIds()).thenReturn(Set.of());
        assertThat(service().detail("steam:570").game().analysisAvailability()).isEqualTo("UNAVAILABLE");
    }
}
