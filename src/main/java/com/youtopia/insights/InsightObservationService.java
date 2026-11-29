package com.youtopia.insights;

import com.youtopia.games.GameVideoRepository;
import com.youtopia.steam.domain.CcuObservation;
import com.youtopia.steam.repository.CcuRepository;
import java.time.Instant;
import java.util.*;
import java.util.function.Supplier;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataRetrievalFailureException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.support.TransactionTemplate;

/** Bounded read-only source facts at the review snapshot's cutoff, not model opinions. */
@Service
public class InsightObservationService {
    private final Supplier<CcuRepository> ccu;
    private final Supplier<GameVideoRepository> videos;
    private final PlatformTransactionManager transactions;
    @Autowired
    public InsightObservationService(ObjectProvider<CcuRepository> ccu,ObjectProvider<GameVideoRepository> videos,
                                     @Qualifier("transactionManager") PlatformTransactionManager transactions) {
        this.ccu=ccu::getIfAvailable;this.videos=videos::getIfAvailable;this.transactions=transactions;
    }
    /** Explicit adapters for isolated tests, without a live database or application context. */
    public InsightObservationService(CcuRepository ccu,GameVideoRepository videos) {
        this.ccu=()->ccu;this.videos=()->videos;this.transactions=null;
    }
    public InsightContext.ObservationFacts facts(ReviewInsights.View view) {
        if(view==null||view.window()==null||view.window().from()==null||view.window().to()==null
            ||!view.window().from().isBefore(view.window().to()))throw new IllegalArgumentException("Observation window required");
        var metrics=new ArrayList<ReviewInsights.Metric>();var sources=new ArrayList<InsightContext.SourceFact>();
        ccu(view,metrics,sources);videos(view,metrics,sources);
        return new InsightContext.ObservationFacts(metrics,sources);
    }
    private <T> T read(Supplier<T> operation) {
        if(transactions==null)return operation.get();
        // Separate transactions: a denied video view must not poison the CCU read, or vice versa.
        var tx=new TransactionTemplate(transactions);tx.setReadOnly(true);tx.setTimeout(3);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        tx.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
        return tx.execute(status->operation.get());
    }
    private void ccu(ReviewInsights.View view,List<ReviewInsights.Metric> metrics,List<InsightContext.SourceFact> sources) {
        String source="STEAM_CCU",population="CCU_OBSERVATION_POINTS_IN_SNAPSHOT_WINDOW";
        var adapter=ccu.get();
        if(adapter==null){sources.add(source(view,source,"NOT_CONFIGURED",null,population,List.of(),"CCU 조회 원천이 설정되지 않았습니다."));return;}
        try {
            var rows=read(()->adapter.findObservations(view.appId(),view.window().from(),view.window().to()));
            if(rows==null||rows.size()>10000)throw new DataRetrievalFailureException("Invalid bounded CCU series");
            var points=new TreeMap<Instant,CcuObservation>();
            for(var row:rows){
                if(row==null)throw new DataRetrievalFailureException("Invalid CCU point");
                if(row.scheduledAt().isBefore(view.window().from())||!row.scheduledAt().isBefore(view.window().to())
                    ||row.observedAt().isAfter(view.window().to()))continue;
                points.merge(row.scheduledAt(),row,(a,b)->Comparator.comparing(CcuObservation::observedAt)
                    .thenComparingLong(CcuObservation::observationId).compare(a,b)>=0?a:b);
            }
            if(points.isEmpty()){sources.add(source(view,source,"EMPTY",null,population,List.of(),"선택 범위에 확인된 CCU 관측이 없습니다. 동접자 0명을 뜻하지 않습니다."));return;}
            var last=points.lastEntry().getValue();long peak=points.values().stream().mapToLong(CcuObservation::playerCount).max().orElseThrow();
            List<String> ids=List.of("steam.ccu.lastObserved","steam.ccu.peakPeriod");
            metrics.add(new ReviewInsights.Metric(ids.get(0),"선택 범위 마지막 관측 CCU",last.playerCount(),"명",points.size()));
            metrics.add(new ReviewInsights.Metric(ids.get(1),"선택 범위 최고 관측 CCU",peak,"명",points.size()));
            sources.add(source(view,source,"READY",last.observedAt(),population,ids,
                "스냅샷 기간의 실제 관측 지점만 사용합니다. 기준 건수는 관측 지점 수이며, CCU는 판매량·고유 이용자 수가 아닙니다. 관측 사이의 결측과 완전성은 미확인입니다."));
        } catch(DataAccessException|TransactionException|IllegalArgumentException error) {
            sources.add(source(view,source,"SOURCE_UNAVAILABLE",null,population,List.of(),"CCU 원천을 확인하지 못했습니다. 확인되지 않은 수치는 답변에 제공하지 않습니다."));
        }
    }
    private void videos(ReviewInsights.View view,List<ReviewInsights.Metric> metrics,List<InsightContext.SourceFact> sources) {
        String source="YOUTUBE_PUBLISHED_VIDEO",population="QUERY_ASSOCIATED_DISTINCT_VIDEOS_DISCOVERED_BY_CUTOFF";
        var adapter=videos.get();
        if(adapter==null){sources.add(source(view,source,"NOT_CONFIGURED",null,population,List.of(),"게시 영상 조회 원천이 설정되지 않았습니다."));return;}
        try {
            record Batch(String state,List<GameVideoRepository.Video> rows) {}
            var batch=read(()->{String status=adapter.status();return new Batch(status,"AVAILABLE".equals(status)?adapter.videos(view.appId(),view.window().to()):List.of());});
            if(batch==null)throw new DataRetrievalFailureException("Missing video response");
            if(!"AVAILABLE".equals(batch.state())){
                String state=Set.of("PENDING_CONTRACT","PERMISSION_UNCONFIRMED").contains(batch.state())?batch.state():"SOURCE_UNAVAILABLE";
                sources.add(source(view,source,state,null,population,List.of(),"게시 영상의 조회 계약 또는 권한이 확인되지 않았습니다. 영상 수를 추정하지 않습니다."));return;
            }
            if(batch.rows()==null||batch.rows().size()>10000)throw new DataRetrievalFailureException("Invalid bounded video set");
            var unique=new TreeMap<String,GameVideoRepository.Video>();
            for(var row:batch.rows()){
                if(row==null||row.videoId()==null||!row.videoId().matches("[A-Za-z0-9_-]{11}")||row.firstObservedAt()==null)
                    throw new DataRetrievalFailureException("Invalid video source row");
                if(row.firstObservedAt().isAfter(view.window().to()))continue;
                var previous=unique.putIfAbsent(row.videoId(),row);
                if(previous!=null&&!Objects.equals(previous.publishedAt(),row.publishedAt()))
                    throw new DataRetrievalFailureException("Conflicting video publication");
            }
            long count=unique.values().stream().filter(row->row.publishedAt()!=null
                &&!row.publishedAt().isBefore(view.window().from())&&row.publishedAt().isBefore(view.window().to())).count();
            String id="youtube.publishedObservedVideos";
            metrics.add(new ReviewInsights.Metric(id,"선택 기간의 검색어 연결 영상 게시 관측 수",count,"개",unique.size()));
            Instant latest=unique.values().stream().map(GameVideoRepository.Video::firstObservedAt).max(Comparator.naturalOrder()).orElse(null);
            sources.add(source(view,source,unique.isEmpty()?"EMPTY":"READY",latest,population,List.of(id),
                "기준 시각까지 발견한 검색어 연결 고유 영상 중 게시 시각이 선택 범위에 있는 건수입니다. YouTube 전체 업로드 수·내용 관련성·조회수 증가량을 뜻하지 않습니다. 시각 누락은 기간 건수에서 제외됩니다."));
        } catch(DataAccessException|TransactionException|IllegalArgumentException error) {
            sources.add(source(view,source,"SOURCE_UNAVAILABLE",null,population,List.of(),"게시 영상 원천을 확인하지 못했습니다. 확인되지 않은 수치는 답변에 제공하지 않습니다."));
        }
    }
    private static InsightContext.SourceFact source(ReviewInsights.View view,String source,String state,Instant observedAt,
                                                    String population,List<String> ids,String note) {
        return new InsightContext.SourceFact(source,state,view.window().from(),view.window().to(),observedAt,population,ids,note);
    }
}
