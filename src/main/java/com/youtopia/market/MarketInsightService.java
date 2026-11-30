package com.youtopia.market;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.steam.service.CcuRequestBudget;
import java.math.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.util.*;
import java.util.function.Supplier;
import org.springframework.beans.factory.annotation.*;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataRetrievalFailureException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.*;
import org.springframework.transaction.support.TransactionTemplate;
import static com.youtopia.market.MarketInsights.*;

@Service
public class MarketInsightService {
    private static final Set<String> STATES=Set.of("READY","NO_ELIGIBLE_GAMES","INSUFFICIENT_COMPLETE_SLOTS");
    private static final Set<String> COMPARISONS=Set.of("NOT_REQUESTED","NO_ELIGIBLE_GAMES","INSUFFICIENT_PAIRED_SLOTS","ZERO_BASELINE","READY");
    private static final Set<String> IDS=Set.of("ccu.meanTotal","ccu.gameMedian","ccu.gameQ25","ccu.gameQ75","concentration.top1Percent","concentration.top3Percent",
        "comparison.currentMean","comparison.previousMean","comparison.changeAbsolute","comparison.changePercent","comparison.ascendingGamePercent");
    private static final Set<String> GAME_IDS=Set.of("game.mean","game.sharePercent","game.cumulativePercentile","game.comparisonCurrentMean","game.comparisonPreviousMean","game.changeAbsolute","game.changePercent");
    private static final BigDecimal TOLERANCE=new BigDecimal("0.000000000001");
    private static final BigDecimal ABSOLUTE_TOLERANCE=new BigDecimal("0.0000000001");
    private static final BigDecimal HUNDRED=BigDecimal.valueOf(100);
    private final boolean enabled;private final MarketRepository repository;private final CcuRequestBudget budget;
    private final ObjectMapper json;private final Clock clock;private final PlatformTransactionManager transactions;
    @Autowired
    public MarketInsightService(@Value("${youtopia.eda.enabled:false}")boolean enabled,MarketRepository repository,CcuRequestBudget budget,
        ObjectMapper json,Clock clock,@Qualifier("transactionManager")PlatformTransactionManager transactions){
        this.enabled=enabled;this.repository=repository;this.budget=budget;this.json=json.copy().enable(com.fasterxml.jackson.databind.SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
        this.clock=clock;this.transactions=transactions;
    }
    /** Explicit fake adapters for unit tests; real integration uses the transaction manager. */
    public MarketInsightService(boolean enabled,MarketRepository repository,CcuRequestBudget budget,ObjectMapper json,Clock clock){this(enabled,repository,budget,json,clock,null);}
    private <T>T read(Supplier<T> operation){
        if(transactions==null)return operation.get();
        var tx=new TransactionTemplate(transactions);tx.setReadOnly(true);tx.setTimeout(5);
        tx.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
        return tx.execute(status->operation.get());
    }
    public Catalog catalog(){
        if(!enabled)return catalog("NOT_CONFIGURED",List.of());
        budget.acquire();
        try{return read(()->{
            String state=repository.state();if(!"AVAILABLE".equals(state))return catalog(state,List.of());
            List<Scope> scopes=repository.scopes();if(scopes==null||scopes.size()>1000)throw invalid();
            var seen=new HashSet<String>();
            for(var s:scopes){if(s==null||!validProfile(s.profile())||!id(s.tagId())||!text(s.tagName(),512)||!text(s.sourceLanguage(),32)
                ||!validRun(s.runId())||!Set.of(1,3,7).contains(s.windowDays())||!STATES.contains(s.state())||s.asOf()==null
                ||s.asOf().isAfter(clock.instant())||!seen.add(s.profile()+"/"+s.tagId()))throw invalid();}
            return catalog(scopes.isEmpty()?"EMPTY":"AVAILABLE",scopes);
        });}catch(DataAccessException|TransactionException error){return catalog(sourceState(error),List.of());}
    }
    private static Catalog catalog(String state,List<Scope> scopes){
        if(!Set.of("NOT_CONFIGURED","PENDING_CONTRACT","PERMISSION_UNCONFIRMED","SOURCE_UNAVAILABLE","EMPTY","AVAILABLE").contains(state))state="SOURCE_UNAVAILABLE";
        String message=switch(state){case "AVAILABLE"->"게시된 고정 태그 집계 범위입니다.";case "EMPTY"->"게시된 태그 집계 결과가 없습니다.";
            case "NOT_CONFIGURED"->"태그 시장 집계 조회가 설정되지 않았습니다.";case "PENDING_CONTRACT"->"집계 스키마·조회 뷰 연결이 준비되지 않았습니다.";
            case "PERMISSION_UNCONFIRMED"->"집계 결과를 읽을 권한이 확인되지 않았습니다.";default->"집계 원천을 확인하지 못했습니다.";};
        return new Catalog(state,scopes,message);
    }
    public View view(String profile,long tagId,String runId,Long appId){
        if(!validProfile(profile)||!id(tagId)||runId!=null&&!validRun(runId)||appId!=null&&!id(appId))throw new IllegalArgumentException("Invalid market scope");
        if(!enabled)throw unavailable("NOT_CONFIGURED");
        budget.acquire();
        try{return read(()->{
            String state=repository.state();if(!"AVAILABLE".equals(state))throw unavailable(state);
            var raw=repository.snapshot(profile,tagId,runId).orElseThrow(()->new AccountProblem(HttpStatus.NOT_FOUND,"MARKET_SCOPE_NOT_FOUND","선택한 고정 집계 범위를 찾지 못했습니다."));
            validate(raw);
            if(!raw.profile().equals(profile)||raw.tagId()!=tagId||runId!=null&&!raw.runId().equals(runId))throw invalid();
            List<Benchmark> benchmarks=repository.benchmarks(profile,tagId,raw.runId());
            validateBenchmarks(raw,benchmarks);
            Benchmark selected=null;
            if(appId!=null){selected=benchmarks.stream().filter(b->b.appId()==appId).findFirst().orElseThrow(()->
                new AccountProblem(HttpStatus.NOT_FOUND,"MARKET_BENCHMARK_NOT_FOUND","이 고정 실행의 포함 게임군에서 선택 게임을 찾지 못했습니다."));}
            var result=copy(raw,benchmarks,appId,selected,null);
            final String digest;
            try{digest=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(json.writeValueAsString(result).getBytes(StandardCharsets.UTF_8)));}
            catch(Exception error){throw invalid();}
            return copy(raw,benchmarks,appId,selected,digest);
        });}catch(DataAccessException|TransactionException error){throw unavailable(sourceState(error));}
    }
    private static View copy(View v,List<Benchmark> benchmarks,Long appId,Benchmark selected,String digest){
        return new View(v.state(),v.profile(),v.tagId(),v.tagName(),v.runId(),v.windowDays(),v.slotSeconds(),v.window(),v.asOf(),v.membershipCapturedAt(),
            v.population(),v.calculationVersion(),v.minGameCoverage(),v.minCompleteSlotCoverage(),v.coverage(),v.comparisonState(),v.metrics(),benchmarks,appId,selected,v.limitations(),digest);
    }
    private void validate(View v){
        if(v==null||!STATES.contains(v.state())||!COMPARISONS.contains(v.comparisonState())||!validProfile(v.profile())||!id(v.tagId())||!validRun(v.runId())
            ||!text(v.tagName(),512)||!Set.of(1,3,7).contains(v.windowDays())||v.slotSeconds()<60||v.slotSeconds()>86400||86400%v.slotSeconds()!=0
            ||!"CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM".equals(v.population())||!"tag-ccu-exact-slots-v1".equals(v.calculationVersion())
            ||v.window()==null||v.window().from()==null||v.window().to()==null||v.asOf()==null||v.membershipCapturedAt()==null
            ||v.asOf().isAfter(clock.instant())||v.membershipCapturedAt().isAfter(clock.instant())||v.window().to().isAfter(v.asOf())
            ||!Duration.between(v.window().from(),v.window().to()).equals(Duration.ofSeconds(v.windowDays()*86400L)))throw invalid();
        BigDecimal minGame=decimal(v.minGameCoverage()),minComplete=decimal(v.minCompleteSlotCoverage());
        if(minGame.signum()<=0||minGame.compareTo(BigDecimal.ONE)>0||minComplete.signum()<=0||minComplete.compareTo(BigDecimal.ONE)>0)throw invalid();
        boolean comparisonRequested=!v.comparisonState().equals("NOT_REQUESTED");
        if(comparisonRequested?(v.window().previousFrom()==null||!v.window().previousFrom().equals(v.window().from().minusSeconds(v.windowDays()*86400L))):v.window().previousFrom()!=null)throw invalid();
        var c=v.coverage();
        if(c==null||c.targetGames()<0||c.targetGames()>1000||c.eligibleGames()<0||c.excludedGames()<0||c.targetGames()!=c.eligibleGames()+c.excludedGames()
            ||c.expectedSlots()!=v.windowDays()*86400L/v.slotSeconds()||c.completeSlots()<0||c.completeSlots()>c.expectedSlots()
            ||c.pairedSlots()<0||c.pairedSlots()>c.completeSlots()||!ratio(c.completeSlotCoverage(),c.completeSlots(),c.expectedSlots())
            ||!ratio(c.pairedSlotCoverage(),c.pairedSlots(),c.expectedSlots()))throw invalid();
        if(c.eligibleGames()==0&&(c.completeSlots()!=0||c.pairedSlots()!=0))throw invalid();
        if(v.state().equals("NO_ELIGIBLE_GAMES")!=(c.eligibleGames()==0)
            ||v.state().equals("READY")!=(c.eligibleGames()>0&&decimal(c.completeSlotCoverage()).compareTo(minComplete)>=0))throw invalid();
        validateMetrics(v.metrics(),IDS);
        var m=index(v.metrics());
        for(String key:List.of("ccu.meanTotal","ccu.gameMedian","ccu.gameQ25","ccu.gameQ75"))if(available(m.get(key))!=v.state().equals("READY"))throw invalid();
        if(v.state().equals("READY")){
            BigDecimal total=decimal(m.get("ccu.meanTotal").value());
            for(String key:List.of("concentration.top1Percent","concentration.top3Percent"))if(available(m.get(key))!=(total.signum()>0))throw invalid();
            if(total.signum()>0&&decimal(m.get("concentration.top1Percent").value()).compareTo(decimal(m.get("concentration.top3Percent").value()))>0)throw invalid();
            if(decimal(m.get("ccu.gameQ25").value()).compareTo(decimal(m.get("ccu.gameMedian").value()))>0
                ||decimal(m.get("ccu.gameMedian").value()).compareTo(decimal(m.get("ccu.gameQ75").value()))>0)throw invalid();
        }else if(available(m.get("concentration.top1Percent"))||available(m.get("concentration.top3Percent")))throw invalid();
        boolean comparable=Set.of("READY","ZERO_BASELINE").contains(v.comparisonState());
        if(comparable&&(c.eligibleGames()<1||decimal(c.pairedSlotCoverage()).compareTo(minComplete)<0))throw invalid();
        if(!comparisonRequested&&(c.pairedSlots()!=0||decimal(c.pairedSlotCoverage()).signum()!=0))throw invalid();
        if(comparisonRequested&&c.eligibleGames()==0&&!v.comparisonState().equals("NO_ELIGIBLE_GAMES"))throw invalid();
        if(comparisonRequested&&c.eligibleGames()>0){
            boolean enough=decimal(c.pairedSlotCoverage()).compareTo(minComplete)>=0;
            if(enough!=comparable||!enough&&!v.comparisonState().equals("INSUFFICIENT_PAIRED_SLOTS"))throw invalid();
        }
        for(String key:List.of("comparison.currentMean","comparison.previousMean","comparison.changeAbsolute","comparison.ascendingGamePercent"))if(available(m.get(key))!=comparable)throw invalid();
        if(available(m.get("comparison.changePercent"))!=v.comparisonState().equals("READY"))throw invalid();
        if(comparable){BigDecimal previous=decimal(m.get("comparison.previousMean").value());
            if(v.comparisonState().equals("ZERO_BASELINE")!=(previous.signum()==0))throw invalid();
            BigDecimal current=number(m,"comparison.currentMean"),change=current.subtract(previous);
            same(number(m,"comparison.changeAbsolute"),change);
            if(previous.signum()>0)same(number(m,"comparison.changePercent"),percent(change,previous));
        }
        if(v.limitations()==null||v.limitations().isEmpty()||v.limitations().size()>12||v.limitations().stream().anyMatch(s->!text(s,800)))throw invalid();
    }
    private static void validateBenchmarks(View view,List<Benchmark> benchmarks){
        if(benchmarks==null||benchmarks.size()>1000||benchmarks.size()!=view.coverage().eligibleGames())throw invalid();
        var ids=new HashSet<Long>();var summary=index(view.metrics());
        boolean ready=view.state().equals("READY"),comparable=Set.of("READY","ZERO_BASELINE").contains(view.comparisonState());
        BigDecimal total=ready?number(summary,"ccu.meanTotal"):null;
        var currentMeans=new ArrayList<BigDecimal>();
        BigDecimal currentPairedSum=BigDecimal.ZERO,previousPairedSum=BigDecimal.ZERO;int ascending=0;
        for(var b:benchmarks){
            if(b==null||!id(b.appId())||!ids.add(b.appId())||!text(b.gameName(),512)||b.alignedSlots()!=view.coverage().completeSlots()||b.pairedSlots()!=view.coverage().pairedSlots())throw invalid();
            validateMetrics(b.metrics(),GAME_IDS);
            var m=index(b.metrics());
            if(available(m.get("game.mean"))!=view.state().equals("READY")||available(m.get("game.cumulativePercentile"))!=view.state().equals("READY"))throw invalid();
            for(String key:List.of("game.comparisonCurrentMean","game.comparisonPreviousMean","game.changeAbsolute"))if(available(m.get(key))!=comparable)throw invalid();
            if(available(m.get("game.sharePercent"))!=(ready&&total.signum()>0))throw invalid();
            if(ready){
                BigDecimal mean=number(m,"game.mean");currentMeans.add(mean);
                if(total.signum()>0)same(number(m,"game.sharePercent"),percent(mean,total));
                denominator(m.get("game.mean"),BigDecimal.valueOf(b.alignedSlots()));
                denominator(m.get("game.sharePercent"),total);
                denominator(m.get("game.cumulativePercentile"),BigDecimal.valueOf(benchmarks.size()));
            }
            if(comparable){
                BigDecimal current=number(m,"game.comparisonCurrentMean"),previous=number(m,"game.comparisonPreviousMean");
                if(ready&&b.pairedSlots()==b.alignedSlots())same(current,number(m,"game.mean"));
                BigDecimal change=current.subtract(previous);same(number(m,"game.changeAbsolute"),change);
                if(available(m.get("game.changePercent"))!=(previous.signum()>0))throw invalid();
                if(previous.signum()>0)same(number(m,"game.changePercent"),percent(change,previous));
                currentPairedSum=currentPairedSum.add(current);previousPairedSum=previousPairedSum.add(previous);
                if(current.compareTo(previous)>0)ascending++;
                for(String key:List.of("game.comparisonCurrentMean","game.comparisonPreviousMean","game.changeAbsolute"))
                    denominator(m.get(key),BigDecimal.valueOf(b.pairedSlots()));
                denominator(m.get("game.changePercent"),previous);
            }else if(available(m.get("game.changePercent")))throw invalid();
        }
        if(ready){
            currentMeans.sort(Comparator.naturalOrder());
            BigDecimal sum=currentMeans.stream().reduce(BigDecimal.ZERO,BigDecimal::add);same(total,sum);
            if(total.signum()==0&&currentMeans.stream().anyMatch(n->n.signum()!=0))throw invalid();
            same(number(summary,"ccu.gameMedian"),percentile(currentMeans,0.5));
            same(number(summary,"ccu.gameQ25"),percentile(currentMeans,0.25));
            same(number(summary,"ccu.gameQ75"),percentile(currentMeans,0.75));
            if(total.signum()>0){
                same(number(summary,"concentration.top1Percent"),percent(currentMeans.getLast(),total));
                BigDecimal top3=currentMeans.subList(Math.max(0,currentMeans.size()-3),currentMeans.size()).stream().reduce(BigDecimal.ZERO,BigDecimal::add);
                same(number(summary,"concentration.top3Percent"),percent(top3,total));
            }
            for(var b:benchmarks){
                var m=index(b.metrics());BigDecimal mean=number(m,"game.mean");
                long atOrBelow=currentMeans.stream().filter(n->n.compareTo(mean)<=0).count();
                same(number(m,"game.cumulativePercentile"),percent(BigDecimal.valueOf(atOrBelow),BigDecimal.valueOf(currentMeans.size())));
            }
            denominator(summary.get("ccu.meanTotal"),BigDecimal.valueOf(view.coverage().completeSlots()));
            for(String key:List.of("ccu.gameMedian","ccu.gameQ25","ccu.gameQ75"))denominator(summary.get(key),BigDecimal.valueOf(benchmarks.size()));
            for(String key:List.of("concentration.top1Percent","concentration.top3Percent"))denominator(summary.get(key),total);
        }
        if(comparable){
            same(number(summary,"comparison.currentMean"),currentPairedSum);
            same(number(summary,"comparison.previousMean"),previousPairedSum);
            same(number(summary,"comparison.ascendingGamePercent"),percent(BigDecimal.valueOf(ascending),BigDecimal.valueOf(benchmarks.size())));
            for(String key:List.of("comparison.currentMean","comparison.previousMean","comparison.changeAbsolute"))
                denominator(summary.get(key),BigDecimal.valueOf(view.coverage().pairedSlots()));
            denominator(summary.get("comparison.changePercent"),previousPairedSum);
            denominator(summary.get("comparison.ascendingGamePercent"),BigDecimal.valueOf(benchmarks.size()));
        }
    }
    private static void validateMetrics(List<Metric> metrics,Set<String> expected){
        if(metrics==null||metrics.size()!=expected.size())throw invalid();var seen=new HashSet<String>();
        for(var m:metrics){
            if(m==null||!expected.contains(m.id())||!seen.add(m.id())||!text(m.label(),160)||!Set.of("명","%").contains(m.unit()))throw invalid();
            boolean percent=m.id().endsWith("Percent")||m.id().endsWith("cumulativePercentile");
            if(!m.unit().equals(percent?"%":"명"))throw invalid();
            if(m.denominator()!=null&&decimal(m.denominator()).signum()<0)throw invalid();
            if(m.value()==null){if(!"UNAVAILABLE".equals(m.state())||!text(m.reason(),100))throw invalid();}
            else{
                if(!"AVAILABLE".equals(m.state())||m.reason()!=null)throw invalid();BigDecimal value=decimal(m.value());
                boolean signed=m.id().endsWith("changeAbsolute")||m.id().endsWith("changePercent");
                if(!signed&&value.signum()<0||m.unit().equals("%")&&!signed&&value.compareTo(BigDecimal.valueOf(100))>0)throw invalid();
            }
        }
    }
    private static boolean ratio(String value,long n,long d){
        BigDecimal a=decimal(value);return a.signum()>=0&&a.compareTo(BigDecimal.ONE)<=0&&a.subtract(BigDecimal.valueOf(n).divide(BigDecimal.valueOf(d),MathContext.DECIMAL128)).abs().compareTo(TOLERANCE)<=0;
    }
    private static Map<String,Metric> index(List<Metric> metrics){var result=new HashMap<String,Metric>();metrics.forEach(m->result.put(m.id(),m));return result;}
    private static BigDecimal number(Map<String,Metric> metrics,String id){return decimal(metrics.get(id).value());}
    private static BigDecimal percent(BigDecimal numerator,BigDecimal denominator){return numerator.multiply(HUNDRED).divide(denominator,MathContext.DECIMAL128);}
    private static void same(BigDecimal actual,BigDecimal expected){
        BigDecimal tolerance=ABSOLUTE_TOLERANCE.max(expected.abs().multiply(TOLERANCE));
        if(actual.subtract(expected).abs().compareTo(tolerance)>0)throw invalid();
    }
    private static void denominator(Metric metric,BigDecimal expected){if(available(metric))same(decimal(metric.denominator()),expected);}
    /** PostgreSQL percentile_cont coerces its ordered argument to float8 before interpolation. */
    private static BigDecimal percentile(List<BigDecimal> sorted,double fraction){
        double position=(sorted.size()-1)*fraction;int lower=(int)Math.floor(position),upper=(int)Math.ceil(position);
        double low=sorted.get(lower).doubleValue(),high=sorted.get(upper).doubleValue();
        return BigDecimal.valueOf(low+(high-low)*(position-lower));
    }
    private static boolean available(Metric m){return m.value()!=null;}
    private static BigDecimal decimal(String value){
        if(value==null||value.length()>128||!value.matches("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?"))throw invalid();
        try{return new BigDecimal(value);}catch(NumberFormatException error){throw invalid();}
    }
    static boolean validRun(String value){if(value==null||!value.matches("[1-9][0-9]{0,18}"))return false;try{return Long.parseLong(value)>0;}catch(NumberFormatException e){return false;}}
    static boolean validProfile(String value){return value!=null&&value.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,79}");}
    private static boolean id(long value){return value>0&&value<=4294967295L;}
    private static boolean text(String value,int limit){return value!=null&&!value.isBlank()&&value.codePointCount(0,value.length())<=limit&&value.codePoints().noneMatch(c->c<32&&c!='\n'||c==127);}
    private static DataRetrievalFailureException invalid(){return new DataRetrievalFailureException("Invalid persisted EDA result contract");}
    private static AccountProblem unavailable(String state){return new AccountProblem(HttpStatus.SERVICE_UNAVAILABLE,"MARKET_DATA_UNAVAILABLE","태그 시장 집계 자료를 사용할 수 없습니다. 상태: "+state);}
    private static String sourceState(Throwable error){
        for(Throwable t=error;t!=null;t=t.getCause())if(t instanceof SQLException sql){
            if("42501".equals(sql.getSQLState()))return "PERMISSION_UNCONFIRMED";
            if(sql.getSQLState()!=null&&Set.of("42P01","3F000","42703").contains(sql.getSQLState()))return "PENDING_CONTRACT";
        }
        return "SOURCE_UNAVAILABLE";
    }
}
