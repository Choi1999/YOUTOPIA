package com.youtopia.market;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.steam.service.CcuRequestBudget;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.*;
import org.springframework.dao.DataRetrievalFailureException;
import static com.youtopia.market.MarketInsights.*;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class MarketInsightServiceTest {
    final MarketRepository repository=mock(MarketRepository.class);
    final CcuRequestBudget budget=mock(CcuRequestBudget.class);
    final Clock clock=Clock.fixed(Instant.parse("2026-12-01T00:00:00Z"),ZoneOffset.UTC);
    final ObjectMapper json=new ObjectMapper().findAndRegisterModules();
    MarketInsightService service;
    @BeforeEach void setup(){service=new MarketInsightService(true,repository,budget,json,clock);when(repository.state()).thenReturn("AVAILABLE");}
    @Test void disabledFeatureNeverReadsDatabaseOrRedis(){
        var off=new MarketInsightService(false,repository,budget,json,clock);
        assertThat(off.catalog().state()).isEqualTo("NOT_CONFIGURED");
        assertThatThrownBy(()->off.view("recent",100,null,null)).isInstanceOf(AccountProblem.class);
        verifyNoInteractions(repository,budget);
    }
    @Test void missingAndDeniedAdaptersAreNotEmptyMarkets(){
        when(repository.state()).thenReturn("PENDING_CONTRACT");assertThat(service.catalog().state()).isEqualTo("PENDING_CONTRACT");
        when(repository.state()).thenReturn("PERMISSION_UNCONFIRMED");assertThat(service.catalog().state()).isEqualTo("PERMISSION_UNCONFIRMED");
        assertThatThrownBy(()->service.view("recent",100,null,null)).isInstanceOf(AccountProblem.class);
        verify(repository,never()).snapshot(any(),anyLong(),any());
    }
    @Test void decimalSignedChangesAndSelectedGameAreBoundIntoStableDigest(){
        var source=source("1",false);when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source));
        when(repository.benchmarks("recent",100,"1")).thenReturn(games(false));
        var a=service.view("recent",100,"1",1L);var again=service.view("recent",100,"1",1L);var other=service.view("recent",100,"1",2L);
        assertThat(a.contextDigest()).matches("[0-9a-f]{64}").isEqualTo(again.contextDigest()).isNotEqualTo(other.contextDigest());
        assertThat(a.selectedGame().appId()).isEqualTo(1);assertThat(metric(a,"comparison.changeAbsolute").value()).isEqualTo("-10.125");
        assertThat(metric(a,"ccu.meanTotal").value()).isEqualTo("40.5");
        assertThatThrownBy(()->a.metrics().clear()).isInstanceOf(UnsupportedOperationException.class);
    }
    @Test void fixedOldRunDoesNotFollowNewCurrentPointer(){
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source("1",false)));
        when(repository.snapshot("recent",100,null)).thenReturn(Optional.of(source("2",false)));
        when(repository.benchmarks("recent",100,"1")).thenReturn(games(false));
        String before=service.view("recent",100,"1",null).contextDigest();
        assertThat(service.view("recent",100,"1",null).contextDigest()).isEqualTo(before);
        verify(repository,never()).snapshot("recent",100,null);
    }
    @Test void realZeroIsAvailableWhileZeroTotalSharesAreUnavailable(){
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source("1",true)));
        when(repository.benchmarks("recent",100,"1")).thenReturn(games(true));
        var value=service.view("recent",100,"1",null);
        assertThat(metric(value,"ccu.meanTotal")).extracting(Metric::value,Metric::state).containsExactly("0","AVAILABLE");
        assertThat(metric(value,"concentration.top1Percent")).extracting(Metric::value,Metric::state).containsExactly(null,"UNAVAILABLE");
    }
    @Test void unrecognizedScopeAndMissingSelectedGameFailBeforeAnyProviderCouldBeUsed(){
        for(String run:List.of("0","01","9223372036854775808","1 OR true"))assertThatThrownBy(()->service.view("recent",100,run,null)).isInstanceOf(IllegalArgumentException.class);
        verifyNoInteractions(repository,budget);
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source("1",false)));
        when(repository.benchmarks("recent",100,"1")).thenReturn(games(false));
        assertThatThrownBy(()->service.view("recent",100,"1",999L)).isInstanceOf(AccountProblem.class);
    }
    @Test void corruptNumericOrCoverageContractFailsClosedInsteadOfProducingZero(){
        var raw=source("1",false);var broken=new Coverage(2,2,0,168,168,"0.5",168,"1");
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(copy(raw,broken,raw.metrics())));
        assertThatThrownBy(()->service.view("recent",100,"1",null)).isInstanceOf(AccountProblem.class);
        var metrics=new ArrayList<>(raw.metrics());metrics.set(0,new Metric("ccu.meanTotal","invalid","NaN","명","168","AVAILABLE",null));
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(copy(raw,raw.coverage(),metrics)));
        assertThatThrownBy(()->service.view("recent",100,"1",null)).isInstanceOf(AccountProblem.class);
    }
    @Test void duplicateBenchmarkIdentityAndOversizedCatalogCannotMasqueradeAsComplete(){
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source("1",false)));
        when(repository.benchmarks("recent",100,"1")).thenReturn(List.of(games(false).getFirst(),games(false).getFirst()));
        assertThatThrownBy(()->service.view("recent",100,"1",null)).isInstanceOf(AccountProblem.class);
        when(repository.scopes()).thenReturn(Collections.nCopies(1001,new Scope("recent",100,"합성","korean","1",7,clock.instant(),"READY")));
        assertThat(service.catalog().state()).isEqualTo("SOURCE_UNAVAILABLE");
    }
    @Test void sourceFailureAndEmptyPublishedCatalogRemainDifferent(){
        when(repository.scopes()).thenReturn(List.of());assertThat(service.catalog().state()).isEqualTo("EMPTY");
        when(repository.scopes()).thenThrow(new DataRetrievalFailureException("synthetic private SQL fragment"));
        assertThat(service.catalog()).extracting(Catalog::state,Catalog::message).containsExactly("SOURCE_UNAVAILABLE","집계 원천을 확인하지 못했습니다.");
    }
    @Test void lackOfEligibleObservationsRemainsAnExplicitNullMetricScope(){
        var v=source("1",false);var empty=v.metrics().stream().map(m->metric(m.id(),null,m.unit(),"0")).toList();
        var raw=new View("NO_ELIGIBLE_GAMES",v.profile(),v.tagId(),v.tagName(),v.runId(),v.windowDays(),v.slotSeconds(),v.window(),v.asOf(),v.membershipCapturedAt(),
            v.population(),v.calculationVersion(),v.minGameCoverage(),v.minCompleteSlotCoverage(),new Coverage(2,0,2,168,0,"0",0,"0"),"NO_ELIGIBLE_GAMES",empty,List.of(),null,null,v.limitations(),null);
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(raw));when(repository.benchmarks("recent",100,"1")).thenReturn(List.of());
        var actual=service.view("recent",100,"1",null);
        assertThat(actual.state()).isEqualTo("NO_ELIGIBLE_GAMES");assertThat(actual.metrics()).allSatisfy(m->{assertThat(m.value()).isNull();assertThat(m.state()).isEqualTo("UNAVAILABLE");});
    }
    @Test void individuallyPlausibleButAlgebraicallyFalseGroupMetricsAreRejected(){
        var source=source("1",false);when(repository.benchmarks("recent",100,"1")).thenReturn(games(false));
        for(var bad:Map.ofEntries(Map.entry("ccu.meanTotal","41.5"),Map.entry("ccu.gameMedian","21"),Map.entry("ccu.gameQ25","16"),
            Map.entry("ccu.gameQ75","27"),Map.entry("concentration.top1Percent","1"),Map.entry("concentration.top3Percent","2"),
            Map.entry("comparison.currentMean","45"),Map.entry("comparison.previousMean","55"),Map.entry("comparison.changeAbsolute","999"),
            Map.entry("comparison.changePercent","999"),Map.entry("comparison.ascendingGamePercent","100")).entrySet()){
            when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(copy(source,source.coverage(),change(source.metrics(),bad.getKey(),bad.getValue(),null))));
            assertThatThrownBy(()->service.view("recent",100,"1",null)).as(bad.getKey()).isInstanceOf(AccountProblem.class);
        }
    }
    @Test void FalseGameSharesTiePositionsAndPairedValuesAreRejected(){
        var source=source("1",false);when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source));
        for(var bad:Map.of("game.sharePercent","35","game.cumulativePercentile","90","game.changeAbsolute","7","game.changePercent","-50",
            "game.comparisonPreviousMean","13").entrySet()){
            var original=games(false);var first=original.getFirst();var changed=new Benchmark(first.appId(),first.gameName(),first.alignedSlots(),first.pairedSlots(),change(first.metrics(),bad.getKey(),bad.getValue(),null));
            when(repository.benchmarks("recent",100,"1")).thenReturn(List.of(changed,original.getLast()));
            assertThatThrownBy(()->service.view("recent",100,"1",null)).as(bad.getKey()).isInstanceOf(AccountProblem.class);
        }
    }
    @Test void missingGamePercentageWithPositiveBaselineAndFakedDenominatorAreRejected(){
        var source=source("1",false);when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(source));var original=games(false);var first=original.getFirst();
        for(var changed:List.of(change(first.metrics(),"game.changePercent",null,null),change(first.metrics(),"game.sharePercent","25","999"))){
            when(repository.benchmarks("recent",100,"1")).thenReturn(List.of(new Benchmark(first.appId(),first.gameName(),168,168,changed),original.getLast()));
            assertThatThrownBy(()->service.view("recent",100,"1",null)).isInstanceOf(AccountProblem.class);
        }
    }
    @Test void zeroTiePositionsMustIncludeEveryEqualGame(){
        var raw=source("1",true);var original=games(true);var first=original.getFirst();
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(raw));
        when(repository.benchmarks("recent",100,"1")).thenReturn(List.of(new Benchmark(1,first.gameName(),168,168,change(first.metrics(),"game.cumulativePercentile","50",null)),original.getLast()));
        assertThatThrownBy(()->service.view("recent",100,"1",null)).isInstanceOf(AccountProblem.class);
    }
    @Test void zeroBaselineOfOneGameWithPositiveTagBaselineHasNoGamePercentage(){
        var raw=source("1",false);var group=change(raw.metrics(),"comparison.previousMean","40.5",null);
        group=change(group,"comparison.changeAbsolute","0",null);group=change(group,"comparison.changePercent","0","40.5");
        group=change(group,"comparison.ascendingGamePercent","50",null);
        when(repository.snapshot("recent",100,"1")).thenReturn(Optional.of(copy(raw,raw.coverage(),group)));
        var first=games(false).getFirst();var second=games(false).getLast();
        var a=change(first.metrics(),"game.comparisonPreviousMean","0",null);a=change(a,"game.changeAbsolute","10.125",null);a=change(a,"game.changePercent",null,"0");
        var b=change(second.metrics(),"game.comparisonPreviousMean","40.5",null);b=change(b,"game.changeAbsolute","-10.125",null);b=change(b,"game.changePercent","-25","40.5");
        var validFirst=new Benchmark(1,first.gameName(),168,168,a);var validSecond=new Benchmark(2,second.gameName(),168,168,b);
        when(repository.benchmarks("recent",100,"1")).thenReturn(List.of(validFirst,validSecond));
        assertThat(service.view("recent",100,"1",1L).selectedGame().metrics().stream().filter(m->m.id().equals("game.changePercent")).findFirst().orElseThrow().value()).isNull();
        when(repository.benchmarks("recent",100,"1")).thenReturn(List.of(new Benchmark(1,first.gameName(),168,168,change(a,"game.changePercent","10","0")),validSecond));
        assertThatThrownBy(()->service.view("recent",100,"1",1L)).isInstanceOf(AccountProblem.class);
    }
    static Metric metric(View view,String id){return view.metrics().stream().filter(m->m.id().equals(id)).findFirst().orElseThrow();}
    static List<Metric> change(List<Metric> metrics,String id,String value,String denominator){
        return metrics.stream().map(m->m.id().equals(id)?new Metric(m.id(),m.label(),value,m.unit(),denominator==null?m.denominator():denominator,
            value==null?"UNAVAILABLE":"AVAILABLE",value==null?"SYNTHETIC_UNAVAILABLE":null):m).toList();
    }
    static Metric metric(String id,String value,String unit,String denominator){return new Metric(id,"합성 관측 지표",value,unit,denominator,value==null?"UNAVAILABLE":"AVAILABLE",value==null?"ZERO_OR_UNAVAILABLE":null);}
    static View source(String run,boolean zero){
        var metrics=List.of(metric("ccu.meanTotal",zero?"0":"40.5","명","168"),metric("ccu.gameMedian",zero?"0":"20.25","명","2"),
            metric("ccu.gameQ25",zero?"0":"15.1875","명","2"),metric("ccu.gameQ75",zero?"0":"25.3125","명","2"),
            metric("concentration.top1Percent",zero?null:"75","%",zero?"0":"40.5"),metric("concentration.top3Percent",zero?null:"100","%",zero?"0":"40.5"),
            metric("comparison.currentMean",zero?"0":"40.5","명","168"),metric("comparison.previousMean",zero?"0":"50.625","명","168"),
            metric("comparison.changeAbsolute",zero?"0":"-10.125","명","168"),metric("comparison.changePercent",zero?null:"-20","%",zero?"0":"50.625"),
            metric("comparison.ascendingGamePercent","0","%","2"));
        Instant to=Instant.parse("2026-11-30T00:00:00Z");
        return new View("READY","recent",100,"합성 태그",run,7,3600,new Window(to.minusSeconds(604800),to,to.minusSeconds(1209600)),to,to,
            "CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM","tag-ccu-exact-slots-v1","0.8","0.8",new Coverage(2,2,0,168,168,"1",168,"1"),zero?"ZERO_BASELINE":"READY",metrics,List.of(),null,null,List.of("합성 범위·해석 한계"),null);
    }
    static List<Benchmark> games(boolean zero){
        var result=new ArrayList<Benchmark>();
        for(int i=1;i<=2;i++)result.add(new Benchmark(i,"합성 게임 "+i,168,168,List.of(
            metric("game.mean",zero?"0":i==1?"10.125":"30.375","명","168"),
            metric("game.sharePercent",zero?null:i==1?"25":"75","%",zero?"0":"40.5"),
            metric("game.cumulativePercentile",zero?"100":i==1?"50":"100","%","2"),
            metric("game.comparisonCurrentMean",zero?"0":i==1?"10.125":"30.375","명","168"),
            metric("game.comparisonPreviousMean",zero?"0":i==1?"12.65625":"37.96875","명","168"),
            metric("game.changeAbsolute",zero?"0":i==1?"-2.53125":"-7.59375","명","168"),
            metric("game.changePercent",zero?null:"-20","%",zero?"0":i==1?"12.65625":"37.96875"))));
        return result;
    }
    static View copy(View v,Coverage c,List<Metric> m){return new View(v.state(),v.profile(),v.tagId(),v.tagName(),v.runId(),v.windowDays(),v.slotSeconds(),v.window(),v.asOf(),v.membershipCapturedAt(),
        v.population(),v.calculationVersion(),v.minGameCoverage(),v.minCompleteSlotCoverage(),c,v.comparisonState(),m,List.of(),null,null,v.limitations(),null);}
}
