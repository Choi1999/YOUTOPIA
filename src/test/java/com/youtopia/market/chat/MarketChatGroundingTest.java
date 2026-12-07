package com.youtopia.market.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.chat.ChatFailure;
import com.youtopia.market.MarketInsights.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.assertj.core.api.Assertions.*;

class MarketChatGroundingTest {
    private MarketChatProvider.Context context(View view){
        var p=new MarketChatContracts.Prepared(view.profile(),view.tagId(),view.runId(),view.selectedAppId(),view.contextDigest(),"b".repeat(64),
            MarketQuestion.SUMMARY.name(),MarketQuestion.SUMMARY.text,true,"READY",MarketChatContracts.metrics(view),view.coverage(),view.window(),MarketChatGrounding.limitations(view));
        return new MarketChatProvider.Context(MarketQuestion.SUMMARY,MarketQuestion.SUMMARY.text,view,p);
    }
    private MarketChatProvider.Context context(){return context(MarketChatFixtures.view());}
    private MarketChatProvider.Result point(String text,String... ids){
        return new MarketChatProvider.Result("선택 관측 범위를 확인합니다.",
            List.of(new MarketChatProvider.Point(text,List.of(ids))),List.of(),List.of(),List.of(),List.of());
    }
    private View pairedGrowth(String tagName,String selectedDelta,String selectedPercent){
        var v=MarketChatFixtures.view();
        var metrics=v.metrics().stream().map(m->switch(m.id()){
            case "ccu.meanTotal"->MarketChatFixtures.m(m.id(),"100","명");
            case "comparison.currentMean"->MarketChatFixtures.m(m.id(),"105","명");
            case "comparison.previousMean"->MarketChatFixtures.m(m.id(),"103","명");
            case "comparison.changeAbsolute"->MarketChatFixtures.m(m.id(),"2","명");
            case "comparison.changePercent"->MarketChatFixtures.m(m.id(),"1.94174757281553","%");
            default->m;
        }).toList();
        var selected=new Benchmark(570,"합성 선택 게임",167,145,List.of(MarketChatFixtures.m("game.mean","30","명"),
            MarketChatFixtures.m("game.cumulativePercentile","100","%"),MarketChatFixtures.m("game.changeAbsolute",selectedDelta,"명"),
            MarketChatFixtures.m("game.changePercent",selectedPercent,"%")));
        return new View(v.state(),v.profile(),v.tagId(),tagName,v.runId(),v.windowDays(),v.slotSeconds(),v.window(),v.asOf(),v.membershipCapturedAt(),
            v.population(),v.calculationVersion(),v.minGameCoverage(),v.minCompleteSlotCoverage(),new Coverage(22,9,13,168,167,"0.994047619047619",145,"0.863095238095238"),
            v.comparisonState(),metrics,List.of(selected),570L,selected,v.limitations(),v.contextDigest());
    }
    @Test void providerGetsRollingPairedSlotAndSelectedTagBoundsWithoutInventingHistory()throws Exception {
        var c=context(pairedGrowth("합성 스포츠 태그","-1.84","-5.75"));
        var input=new ObjectMapper().findAndRegisterModules().readTree(OpenAiMarketChatProvider.validateInputBounds(c,new ObjectMapper().findAndRegisterModules()));
        var b=input.path("interpretationBounds");
        assertThat(b.path("periodKind").asText()).isEqualTo("ROLLING_WINDOW_NOT_CALENDAR_WEEK");
        assertThat(b.path("historicalTrendAvailable").asBoolean()).isFalse();
        assertThat(b.path("calendarWeekAggregateAvailable").asBoolean()).isFalse();
        assertThat(b.path("entireTargetCohortIncluded").asBoolean()).isFalse();
        assertThat(b.path("audienceSkillAndDifficultyEvidenceAvailable").asBoolean()).isFalse();
        assertThat(b.path("selectedGameAlignedSlots").asLong()).isEqualTo(167);
        assertThat(b.path("selectedGamePairedSlots").asLong()).isEqualTo(145);
        assertThat(input.path("coverage").path("eligibleGames").asInt()).isEqualTo(9);
        assertThat(input.path("metrics").toString()).contains("1.94174757281553","-5.75");
    }
    @Test void growthDirectionUsesPairedComparisonInsteadOfFullWindowCurrentAverage(){
        var c=context(pairedGrowth("합성 스포츠 태그","-1.84","-5.75"));
        assertThatCode(()->OpenAiMarketChatProvider.validate(point("대응 구간에서 게임군의 합산 규모는 증가했습니다.","comparison.changeAbsolute"),c)).doesNotThrowAnyException();
        for(var invalid:List.of(point("대응 구간에서 게임군의 합산 규모는 감소했습니다.","comparison.changeAbsolute"),
            point("대응 구간에서 게임군의 합산 규모는 증가했습니다.","ccu.meanTotal","comparison.previousMean"),
            point("대응 기간 게임군의 변화율은 증가했습니다.","comparison.changeAbsolute"),
            point("대응 구간에서 선택 게임은 증가했습니다.","comparison.changeAbsolute"),
            point("대응 구간에서 선택 게임은 증가했습니다.","selected.game.changeAbsolute"),
            point("현재 전체 평균이 증가했습니다.","comparison.changeAbsolute")))
            assertThatThrownBy(()->OpenAiMarketChatProvider.validate(invalid,c)).isInstanceOf(ChatFailure.class);
        assertThatCode(()->OpenAiMarketChatProvider.validate(point("대응 구간에서 게임군의 변화율은 증가했습니다.","comparison.changeAbsolute","comparison.changePercent"),c)).doesNotThrowAnyException();
        assertThatCode(()->OpenAiMarketChatProvider.validate(point("선택 게임은 대응 구간에서 감소했습니다.","selected.game.changeAbsolute"),c)).doesNotThrowAnyException();
    }
    @Test void sameAppAcrossTagsHasIndependentComparisonAndCannotClaimOtherTagSuperiority(){
        var sports=context(pairedGrowth("합성 스포츠 태그","-1.84","-5.75"));
        var management=context(pairedGrowth("합성 경영 태그","-2.0064","-6.27"));
        assertThat(OpenAiMarketChatProvider.input(sports).get("metrics")).isNotEqualTo(OpenAiMarketChatProvider.input(management).get("metrics"));
        for(var c:List.of(sports,management)){
            assertThat(c.prepared().limitations()).anyMatch(s->s.contains("태그별 슬롯")&&s.contains("보편적 추세가 아닙니다"));
            assertThatThrownBy(()->OpenAiMarketChatProvider.validate(point("선택 게임은 다른 태그보다 성과가 우수합니다.","selected.game.mean"),c)).isInstanceOf(ChatFailure.class);
            assertThatCode(()->OpenAiMarketChatProvider.validate(point("다른 태그와의 직접 비교는 이 자료만으로 할 수 없습니다.","selected.game.mean"),c)).doesNotThrowAnyException();
        }
    }
    @Test void twoRollingPeriodsCannotBecomeCalendarWeeksOrSustainedTrend(){
        for(String text:List.of("이번 주 평균이 감소했습니다.","세 주 연속 하락했습니다.","장기 하락 추세가 이어지고 있습니다.","회복세가 뚜렷합니다.",
            "자료가 부족하지만 장기 상승세가 뚜렷합니다."))
            assertThatThrownBy(()->OpenAiMarketChatProvider.validate(point(text,"comparison.changeAbsolute"),context())).isInstanceOf(ChatFailure.class);
        for(String text:List.of("지속 추세는 이 자료만으로 확인할 수 없습니다.","달력 기준 주간 평균 자료가 아닙니다.","장기 추세 확인에는 추가 이력이 필요합니다.",
            "CCU가 계속 감소하고 있다고 단정할 수 없습니다."))
            assertThatCode(()->OpenAiMarketChatProvider.validate(point(text,"ccu.meanTotal"),context())).doesNotThrowAnyException();
    }
    @Test void ccuDoesNotEstablishDifficultyAudienceOrSkillButCaveatsAreAllowed(){
        for(String text:List.of("이 태그는 숙련자 중심이며 난도가 높습니다.","선택 게임은 초보자에게 적합합니다.","플레이시간으로 이용자의 실력을 판단합니다.","장르 이용자는 모두 완주자입니다."))
            assertThatThrownBy(()->OpenAiMarketChatProvider.validate(point(text,"ccu.meanTotal"),context())).isInstanceOf(ChatFailure.class);
        for(String text:List.of("난도와 이용자층 자료가 없어 판단할 수 없습니다.","플레이시간으로 숙련도를 확정할 수 없습니다.","난도 평가는 이용자층과 선호에 따라 달라질 수 있습니다."))
            assertThatCode(()->OpenAiMarketChatProvider.validate(point(text,"ccu.meanTotal"),context())).doesNotThrowAnyException();
    }
    @Test void excludedGamesAreUnknownAndSummaryCannotAssertUnreferencedGrowth(){
        assertThatThrownBy(()->OpenAiMarketChatProvider.validate(point("제외 게임에는 접속자가 없습니다.","ccu.meanTotal"),context())).isInstanceOf(ChatFailure.class);
        var good=point("제외 게임의 규모와 방향은 이 자료에서 알 수 없습니다.","ccu.meanTotal");
        assertThatCode(()->OpenAiMarketChatProvider.validate(good,context())).doesNotThrowAnyException();
        var bad=new MarketChatProvider.Result("관측 규모는 감소했습니다.",good.observations(),List.of(),List.of(),List.of(),List.of());
        assertThatThrownBy(()->OpenAiMarketChatProvider.validate(bad,context())).isInstanceOf(ChatFailure.class);
    }
    @Test void externalNamesDoNotExemptUnsupportedClaimsFromGrounding(){
        for(String name:List.of("장기 상승세가 뚜렷합니다.","초보자에게 적합합니다.","관측 규모는 99명입니다.","관측 규모: 두 명.")){
            var view=pairedGrowth(name,"-5","-10");
            assertThatThrownBy(()->OpenAiMarketChatProvider.validate(point(name,"ccu.meanTotal"),context(view)))
                .isInstanceOf(ChatFailure.class);
        }
        assertThatCode(()->OpenAiMarketChatProvider.validate(point("선택 게임은 대응 구간에서 감소했습니다.","selected.game.changeAbsolute"),
            context(pairedGrowth("선택 태그","-5","-10")))).doesNotThrowAnyException();
    }
}
