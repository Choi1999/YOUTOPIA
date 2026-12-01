package com.youtopia.insights.chat;

import com.youtopia.insights.ReviewInsights.*;
import com.youtopia.insights.InsightContext.*;
import java.time.*;
import java.util.*;

final class InsightChatFixtures {
    static final UUID SNAPSHOT=UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final String DIGEST="a".repeat(64),KEY="synthetic-insight-key-never-real";
    static final Instant NOW=Instant.parse("2026-11-29T00:00:00Z");
    static View view(){return new View("READY",570,"합성 게임",SNAPSHOT,DIGEST,7,NOW,new Window(NOW.minusSeconds(7*86400),NOW),
        List.of(),"korean","EXPERIMENTAL","b".repeat(64),"v0.6",new Counts(3,2,1,1,1,0),
        List.of(new Aspect("SOUND.MUSIC_BGM","음악","사운드",1,0,0,1)),
        List.of(new Metric("reviews.analyzed","분류 완료",2,"reviews",3),new Metric("aspect.SOUND.MUSIC_BGM.uniqueReviews","음악 평가",1,"reviews",2)),
        List.of(new Evidence("evidence-a","synthetic-review","합성 원문: 음악이 좋다 😀",0,17,"c".repeat(64),NOW.minusSeconds(10),List.of("SOUND.MUSIC_BGM::긍정"),"https://example.invalid/review")),
        List.of("합성 자료이며 일부 범위의 실험 모델 예측입니다."),"공개 합성 자료");}
    static View state(String state,int labeled,List<Evidence> evidence){var v=view();return new View(state,v.appId(),v.gameName(),v.snapshotId(),v.contextDigest(),v.days(),v.asOf(),v.window(),v.genres(),v.language(),v.qualityStatus(),v.modelVersion(),v.taxonomyVersion(),new Counts(1,1,labeled,1-labeled,0,0),v.aspects(),v.metrics(),evidence,v.limitations(),v.message());}
    static Retrieval retrieval(){return new Retrieval("READY","review-lexical-v2","REPRESENTATIVE_SAMPLE",view().evidence(),List.of("원문 메타데이터 표본이며 전체 여론을 보장하지 않습니다."));}
    static ObservationFacts facts(){return new ObservationFacts(List.of(new Metric("steam.ccu.lastObserved","마지막 관측 CCU",100,"players",0)),
        List.of(new SourceFact("STEAM_CCU","READY",NOW.minusSeconds(7*86400),NOW,NOW.minusSeconds(30),"기간 내 저장 관측",List.of("steam.ccu.lastObserved"),"CCU는 판매량이 아닙니다."),
        new SourceFact("YOUTUBE_PUBLISHED_VIDEO","PENDING_CONTRACT",NOW.minusSeconds(7*86400),NOW,null,"연결 영상",List.of(),"게시 영상 원천 미지원")));}
    static Prepared prepared(){var v=view();return new Prepared(v.appId(),v.days(),v.snapshotId(),v.contextDigest(),"d".repeat(64),InsightQuestion.SUMMARY.name(),InsightQuestion.SUMMARY.text,
        retrieval().policy(),retrieval().mode(),true,java.util.stream.Stream.concat(view().metrics().stream().filter(m->!m.id().startsWith("aspect.")),facts().metrics().stream()).toList(),retrieval().evidence(),facts().sources(),retrieval().limitations());}
    static InsightChatProvider.Context context(){return new InsightChatProvider.Context(InsightQuestion.SUMMARY,InsightQuestion.SUMMARY.text,view(),prepared());}
    static View activityView(String state,int count,String coverage){
        var v=view();var metric=new Metric("reviews.published.currentWindow","작성일 기준 선택 범위의 수집 리뷰",count,"reviews",count);
        return new View(state,v.appId(),v.gameName(),v.snapshotId(),v.contextDigest(),v.days(),v.asOf().plusSeconds(86400),v.window(),v.genres(),v.language(),
            v.qualityStatus(),v.modelVersion(),v.taxonomyVersion(),new Counts(count,0,0,0,count==0?0:count-1,count==0?0:1),v.aspects(),List.of(metric),List.of(),v.limitations(),v.message(),
            new RecentActivity(coverage,"REVIEW_CREATED_AT","Asia/Seoul",v.window().to(),v.window(),List.of(),List.of(),List.of("수집 범위의 실제 작성 건수이며 전체 시장의 총량이 아닙니다.")));
    }
    static ObservationFacts activityFacts(View view){return new com.youtopia.insights.InsightObservationService((com.youtopia.steam.repository.CcuRepository)null,(com.youtopia.games.GameVideoRepository)null).facts(view);}
    static InsightChatProvider.Context activityContext(){
        var v=activityView("NOT_ANALYZED",3,"PARTIAL");var sources=activityFacts(v).sources().stream().filter(s->s.source().equals("STEAM_REVIEW_PUBLICATION")).toList();
        var p=new Prepared(v.appId(),v.days(),v.snapshotId(),v.contextDigest(),"d".repeat(64),InsightQuestion.REVIEW_ACTIVITY.name(),InsightQuestion.REVIEW_ACTIVITY.text,
            "review-publication-metrics-v1",InsightQuestion.ACTIVITY_MODE,true,v.metrics(),List.of(),sources,v.recentActivity().limitations());
        return new InsightChatProvider.Context(InsightQuestion.REVIEW_ACTIVITY,InsightQuestion.REVIEW_ACTIVITY.text,v,p);
    }
    static InsightChatProvider.Result activityResult(){return new InsightChatProvider.Result("선택한 범위의 수집 리뷰 작성 건수를 확인할 수 있습니다.",
        List.of(new InsightChatProvider.Point("작성일 기준의 수집 리뷰 건수이며 분류 실패와 보류도 포함합니다.",List.of(),List.of("reviews.published.currentWindow"))),
        List.of(),List.of(),List.of(),List.of("이전 기간의 비교 지표가 없어 증가 여부는 확인할 수 없습니다."));}
    static InsightChatProvider.Result result(){return new InsightChatProvider.Result("음악에 대한 긍정 평가가 관측되었습니다.",
        List.of(new InsightChatProvider.Point("음악을 좋게 평가한 의견이 관측됩니다.",List.of("evidence-a"),List.of("reviews.analyzed"))),
        List.of(new InsightChatProvider.Point("음악이 경험의 장점일 가능성을 살펴볼 수 있습니다.",List.of("evidence-a"),List.of())),
        List.of(new InsightChatProvider.Point("미확정 가설로 음악 취향이 작용했을 수 있으며 추가 의견 확인이 필요합니다.",List.of("evidence-a"),List.of())),
        List.of(new InsightChatProvider.Point("음악 선호를 별도 조사해 개선 방향을 검토할 수 있습니다.",List.of("evidence-a"),List.of())),
        List.of("표본이 제한적이어서 전체 이용자로 일반화할 수 없습니다."));}
    static InsightChatSettings settings(){return new InsightChatSettings(true,KEY,"gpt-6-luna");}
}
