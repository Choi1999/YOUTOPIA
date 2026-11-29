package com.youtopia.insights.chat;

import com.youtopia.insights.ReviewInsights.*;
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
    static InsightChatProvider.Context context(){var v=view();return new InsightChatProvider.Context(InsightQuestion.SUMMARY,InsightQuestion.SUMMARY.text,v,v.aspects(),v.metrics(),v.evidence());}
    static InsightChatProvider.Result result(){return new InsightChatProvider.Result("음악에 대한 긍정 평가가 관측되었습니다.",
        List.of(new InsightChatProvider.Point("음악을 좋게 평가한 의견이 관측됩니다.",List.of("evidence-a"),List.of("aspect.SOUND.MUSIC_BGM.uniqueReviews"))),
        List.of(new InsightChatProvider.Point("음악이 경험의 장점일 가능성을 살펴볼 수 있습니다.",List.of("evidence-a"),List.of())),
        List.of(new InsightChatProvider.Point("미확정 가설로 음악 취향이 작용했을 수 있으며 추가 의견 확인이 필요합니다.",List.of("evidence-a"),List.of())),
        List.of(new InsightChatProvider.Point("음악 선호를 별도 조사해 개선 방향을 검토할 수 있습니다.",List.of("evidence-a"),List.of())),
        List.of("표본이 제한적이어서 전체 이용자로 일반화할 수 없습니다."));}
    static InsightChatSettings settings(){return new InsightChatSettings(true,KEY,"gpt-6-luna");}
}
