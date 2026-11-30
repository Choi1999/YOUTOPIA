package com.youtopia.market.chat;

import com.youtopia.market.MarketInsights.*;
import java.time.Instant;
import java.util.*;

final class MarketChatFixtures {
    static final String PROFILE="synthetic-7d",RUN="9007199254740993",DIGEST="a".repeat(64),KEY="synthetic-market-key-never-real";
    static final Instant NOW=Instant.parse("2026-11-29T00:00:00Z");
    static Metric m(String id,String value,String unit){return new Metric(id,"합성 지표",value,unit,"168",value==null?"UNAVAILABLE":"AVAILABLE",value==null?"NOT_REQUESTED":null);}
    static View view(){
        return new View("READY",PROFILE,19,"합성 협동 태그",RUN,7,3600,new Window(NOW.minusSeconds(7*86400),NOW,NOW.minusSeconds(14*86400)),
            NOW,NOW,"CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM","tag-ccu-exact-slots-v1","0.8","0.8",new Coverage(5,2,3,168,150,"0.892857142857",140,"0.833333333333"),
            "READY",List.of(m("ccu.meanTotal","40.125","명"),m("ccu.gameMedian","20.0625","명"),m("ccu.gameQ25","15.03125","명"),m("ccu.gameQ75","25.09375","명"),
                m("concentration.top1Percent","75","%"),m("concentration.top3Percent","100","%"),m("comparison.currentMean","36.25","명"),
                m("comparison.previousMean","40.5","명"),m("comparison.changeAbsolute","-4.25","명"),m("comparison.changePercent","-10.4938271604938","%"),m("comparison.ascendingGamePercent","50","%")),
            List.of(new Benchmark(570,"합성 게임",150,140,List.of(m("game.mean","30.09375","명"),m("game.sharePercent","75","%"),m("game.cumulativePercentile","100","%")))),
            null,null,List.of("합성 범위이며 전체 Steam을 대표하지 않습니다."),DIGEST);
    }
    static View change(View v,String state,String comparison,List<Metric> metrics,Long appId,Benchmark selected,String digest){
        return new View(state,v.profile(),v.tagId(),v.tagName(),v.runId(),v.windowDays(),v.slotSeconds(),v.window(),v.asOf(),v.membershipCapturedAt(),v.population(),v.calculationVersion(),
            v.minGameCoverage(),v.minCompleteSlotCoverage(),v.coverage(),comparison,metrics,v.benchmarks(),appId,selected,v.limitations(),digest);
    }
    static View selected(){var v=view();return change(v,v.state(),v.comparisonState(),v.metrics(),570L,v.benchmarks().getFirst(),DIGEST);}
    static MarketChatProvider.Result result(){return new MarketChatProvider.Result("선택한 관측 게임군의 규모와 분포를 확인할 수 있습니다.",
        List.of(new MarketChatProvider.Point("공통 관측 시점에서 합산한 평균 규모입니다.",List.of("ccu.meanTotal"))),
        List.of(new MarketChatProvider.Point("중앙값과 함께 비교하면 대형 게임 편중을 살펴볼 수 있습니다.",List.of("ccu.gameMedian"))),
        List.of(),List.of(new MarketChatProvider.Point("포함된 게임과 제외된 게임을 함께 확인해 주세요.",List.of("ccu.meanTotal"))),
        List.of("관측 범위와 충족 조건이 제한된 자료입니다."));}
    static MarketChatSettings settings(){return new MarketChatSettings(true,KEY,"gpt-6-luna");}
}
