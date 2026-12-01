package com.youtopia.insights;

import com.youtopia.games.GameVideoRepository;
import com.youtopia.steam.domain.CcuObservation;
import com.youtopia.steam.repository.CcuRepository;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.dao.PermissionDeniedDataAccessException;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class InsightObservationServiceTest {
    private final Instant to=Instant.parse("2026-11-30T00:00:00Z"),from=to.minusSeconds(7*86400);
    private final CcuRepository ccu=mock(CcuRepository.class);
    private final GameVideoRepository videos=mock(GameVideoRepository.class);
    private ReviewInsights.View view(){return new ReviewInsights.View("READY",570,"합성 게임",UUID.randomUUID(),"a".repeat(64),7,to,
        new ReviewInsights.Window(from,to),List.of(),"korean","EXPERIMENTAL","b".repeat(64),"v0.6",
        new ReviewInsights.Counts(2,2,1,1,0,0),List.of(),List.of(),List.of(),List.of(),"합성 자료");}
    private CcuObservation point(long id,long secondsAgo,long players){return new CcuObservation(id,to.minusSeconds(secondsAgo),to.minusSeconds(secondsAgo).plusSeconds(1),players);}
    @Test void factsUseSnapshotCutoffDeduplicateSlotsAndPreserveActualZero(){
        when(ccu.findObservations(570,from,to)).thenReturn(List.of(point(1,100,200),point(2,100,300),point(3,50,0),point(4,8*86400,900),new CcuObservation(5,to,to,999)));
        when(videos.status()).thenReturn("AVAILABLE");
        var first=new GameVideoRepository.Video("abcdefghijk","합성",from,to.minusSeconds(20));
        when(videos.videos(570,to)).thenReturn(List.of(first,first,new GameVideoRepository.Video("bcdefghijkl","경계",to,to.minusSeconds(10)),
            new GameVideoRepository.Video("cdefghijklm","누락",null,to.minusSeconds(5)),new GameVideoRepository.Video("defghijklmn","미래 발견",from,to.plusSeconds(1))));
        var result=new InsightObservationService(ccu,videos).facts(view());
        assertThat(result.metrics()).extracting(ReviewInsights.Metric::value).containsExactly(0L,300L,1L);
        assertThat(result.metrics().getFirst().denominator()).isEqualTo(2);
        assertThat(result.metrics().getLast().denominator()).isEqualTo(3);
        assertThat(result.sources()).extracting(InsightContext.SourceFact::state).containsExactly("READY","READY");
        assertThat(result.sources()).allMatch(s->s.from().equals(from)&&s.to().equals(to));
        verify(ccu).findObservations(570,from,to);verify(videos).videos(570,to);
    }
    @Test void failedCcuDoesNotHideAvailableVideosAndNoExceptionMessageLeaks(){
        when(ccu.findObservations(570,from,to)).thenThrow(new PermissionDeniedDataAccessException("synthetic-private-value",null));
        when(videos.status()).thenReturn("AVAILABLE");when(videos.videos(570,to)).thenReturn(List.of());
        var result=new InsightObservationService(ccu,videos).facts(view());
        assertThat(result.sources()).extracting(InsightContext.SourceFact::state).containsExactly("SOURCE_UNAVAILABLE","EMPTY");
        assertThat(result.metrics()).hasSize(1);assertThat(result.metrics().getFirst().value()).isZero();
        assertThat(result.toString()).doesNotContain("synthetic-private-value");
    }
    @Test void unconfiguredAndPermissionUnknownNeverInventZeroMetrics(){
        when(ccu.findObservations(570,from,to)).thenReturn(List.of());when(videos.status()).thenReturn("PERMISSION_UNCONFIRMED");
        var result=new InsightObservationService(ccu,videos).facts(view());
        assertThat(result.metrics()).isEmpty();
        assertThat(result.sources()).extracting(InsightContext.SourceFact::state).containsExactly("EMPTY","PERMISSION_UNCONFIRMED");
        verify(videos,never()).videos(anyLong(),any());
        assertThat(new InsightObservationService((CcuRepository)null,(GameVideoRepository)null).facts(view()).sources())
            .extracting(InsightContext.SourceFact::state).containsExactly("NOT_CONFIGURED","NOT_CONFIGURED");
    }
    @Test void conflictingPublicationsCannotBecomeAConfidentCount(){
        when(ccu.findObservations(570,from,to)).thenReturn(List.of());when(videos.status()).thenReturn("AVAILABLE");
        when(videos.videos(570,to)).thenReturn(List.of(new GameVideoRepository.Video("abcdefghijk","a",from,from),
            new GameVideoRepository.Video("abcdefghijk","b",from.plusSeconds(1),from)));
        var result=new InsightObservationService(ccu,videos).facts(view());
        assertThat(result.metrics()).isEmpty();assertThat(result.sources().getLast().state()).isEqualTo("SOURCE_UNAVAILABLE");
    }
    private ReviewInsights.View publicationView(String coverage,long metricCount){
        var v=view();return new ReviewInsights.View("NOT_ANALYZED",v.appId(),v.gameName(),v.snapshotId(),v.contextDigest(),v.days(),to.plusSeconds(86400),
            v.window(),v.genres(),v.language(),v.qualityStatus(),v.modelVersion(),v.taxonomyVersion(),new ReviewInsights.Counts(2,0,0,0,1,1),List.of(),
            List.of(new ReviewInsights.Metric(InsightObservationService.PUBLICATION_METRIC,"작성일 기준 수집 리뷰",metricCount,"reviews",2)),List.of(),List.of(),v.message(),
            new ReviewInsights.RecentActivity(coverage,"REVIEW_CREATED_AT","Asia/Seoul",to,v.window(),List.of(),List.of(),List.of()));
    }
    @Test void publicationSourceUsesCreatedAtScopeAndIncludesFailedAndAbstainedReviews(){
        var result=new InsightObservationService((CcuRepository)null,(GameVideoRepository)null).facts(publicationView("PARTIAL",2));
        var source=result.sources().getFirst();
        assertThat(source.source()).isEqualTo("STEAM_REVIEW_PUBLICATION");assertThat(source.state()).isEqualTo("PARTIAL");
        assertThat(source.from()).isEqualTo(from);assertThat(source.to()).isEqualTo(to);assertThat(source.observedAt()).isNull();
        assertThat(source.metricIds()).containsExactly("reviews.published.currentWindow");
        assertThat(source.note()).contains("REVIEW_CREATED_AT","Asia/Seoul","일부 수집","실패·보류","과거 리뷰");
        // No duplicate metric is created: the ReviewInsightService already owns the selected-window count.
        assertThat(result.metrics()).isEmpty();
    }
    @Test void completeQueryRemainsScopedAndMismatchingOrMissingCountCannotAcquirePublicationSource(){
        var service=new InsightObservationService((CcuRepository)null,(GameVideoRepository)null);
        var source=service.facts(publicationView("COMPLETE_FOR_QUERY",2)).sources().getFirst();
        assertThat(source.state()).isEqualTo("COMPLETE_FOR_QUERY");
        assertThat(source.note()).contains("선택한 게임·언어·작성일 범위","Steam 전체 게임").doesNotContain("일부 수집된");
        assertThat(service.facts(publicationView("PARTIAL",1)).sources()).noneMatch(s->s.source().equals("STEAM_REVIEW_PUBLICATION"));
        assertThat(InsightObservationService.supportsPublicationCount(view())).isFalse();
    }
}
