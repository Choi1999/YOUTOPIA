package com.youtopia.market;

import java.math.BigDecimal;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.util.*;
import org.springframework.dao.DataRetrievalFailureException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import static com.youtopia.market.MarketInsights.*;

@Repository
public class JdbcMarketRepository implements MarketRepository {
    private static final BigDecimal HUNDRED=BigDecimal.valueOf(100);
    private static final String SUMMARY="youtopia_eda.v_tag_run_summary";
    private static final String CURRENT="youtopia_eda.v_current_tag_summary";
    private static final String BENCHMARK="youtopia_eda.v_tag_run_benchmarks";
    private final JdbcTemplate jdbc;
    public JdbcMarketRepository(JdbcTemplate jdbc){this.jdbc=jdbc;}

    @Override public String state(){
        for(String name:List.of(SUMMARY,CURRENT,BENCHMARK)){
            Boolean exists=jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL",Boolean.class,name);
            if(!Boolean.TRUE.equals(exists))return "PENDING_CONTRACT";
            if(!Boolean.TRUE.equals(jdbc.queryForObject("SELECT has_table_privilege(to_regclass(?),'SELECT')",Boolean.class,name)))
                return "PERMISSION_UNCONFIRMED";
        }
        return "AVAILABLE";
    }
    @Override public List<Scope> scopes(){
        return jdbc.query("SELECT profile,tag_id,tag_name,source_language,run_id,window_days,as_of,state FROM "+CURRENT+
            " ORDER BY profile,tag_name COLLATE \"C\",tag_id LIMIT 1001",(r,n)->new Scope(r.getString("profile"),positive(r,"tag_id"),
                r.getString("tag_name"),r.getString("source_language"),Long.toString(positive(r,"run_id")),
                r.getInt("window_days"),instant(r,"as_of",false),r.getString("state")));
    }
    @Override public Optional<View> snapshot(String profile,long tagId,String runId){
        String view=runId==null?CURRENT:SUMMARY;
        var args=new ArrayList<Object>();args.add(profile);args.add(tagId);
        String filter=" WHERE profile=? AND tag_id=?";
        if(runId!=null){filter+=" AND run_id=?";args.add(Long.parseLong(runId));}
        var found=jdbc.query("SELECT * FROM "+view+filter+" LIMIT 2",(r,n)->summary(r),args.toArray());
        if(found.size()>1)throw invalid();
        return found.stream().findFirst();
    }
    @Override public List<Benchmark> benchmarks(String profile,long tagId,String runId){
        return jdbc.query("SELECT g.*,t.eligible_games,t.mean_total_ccu FROM "+BENCHMARK+" g JOIN "+SUMMARY+
            " t ON t.run_id=g.run_id AND t.tag_id=g.tag_id AND t.profile=g.profile"+
            " WHERE g.profile=? AND g.tag_id=? AND g.run_id=? ORDER BY g.aligned_mean_ccu DESC NULLS LAST,g.app_id LIMIT 1001",
            (r,n)->{
                String denom=decimal(r,"mean_total_ccu");
                String paired=Long.toString(nonnegative(r,"paired_slots")),aligned=Long.toString(nonnegative(r,"aligned_slots"));
                String zeroReason="0".equals(denom)?"ZERO_TOTAL":"INSUFFICIENT_OBSERVATIONS";
                var metrics=List.of(
                    metric(r,"game.mean","같은 공통 슬롯의 게임 평균 CCU","aligned_mean_ccu","명",aligned,"INSUFFICIENT_OBSERVATIONS",false),
                    metric(r,"game.sharePercent","포함 게임군 내 CCU 비중","share_of_tag","%",denom,zeroReason,true),
                    metric(r,"game.cumulativePercentile","같은 값 이하 게임의 누적 비율 · 동률 포함","benchmark_fraction","%",Long.toString(nonnegative(r,"eligible_games")),"INSUFFICIENT_OBSERVATIONS",true),
                    metric(r,"game.comparisonCurrentMean","비교 공통 슬롯의 현재 게임 평균","comparison_current_mean","명",paired,"COMPARISON_UNAVAILABLE",false),
                    metric(r,"game.comparisonPreviousMean","비교 공통 슬롯의 이전 게임 평균","comparison_previous_mean","명",paired,"COMPARISON_UNAVAILABLE",false),
                    metric(r,"game.changeAbsolute","비교 공통 슬롯의 게임 증감","change_absolute","명",paired,"COMPARISON_UNAVAILABLE",false),
                    metric(r,"game.changePercent","비교 공통 슬롯의 게임 증감률","change_percent","%",decimal(r,"comparison_previous_mean"),"COMPARISON_UNAVAILABLE_OR_ZERO_BASELINE",false));
                return new Benchmark(positive(r,"app_id"),r.getString("game_name"),Long.parseLong(aligned),Long.parseLong(paired),metrics);
            },profile,tagId,Long.parseLong(runId));
    }

    private static View summary(ResultSet r)throws SQLException{
        String state=r.getString("state"),comparison=r.getString("comparison_state");
        int eligible=integer(r,"eligible_games"),target=integer(r,"target_games"),excluded=integer(r,"excluded_games");
        long complete=nonnegative(r,"complete_slots"),expected=nonnegative(r,"expected_slots"),paired=nonnegative(r,"paired_slots");
        var coverage=new Coverage(target,eligible,excluded,expected,complete,decimal(r,"complete_slot_coverage"),paired,decimal(r,"paired_slot_coverage"));
        String count=Long.toString(complete),population=Integer.toString(eligible),pairedCount=Long.toString(paired),total=decimal(r,"mean_total_ccu");
        var metrics=List.of(
            metric(r,"ccu.meanTotal","같은 공통 슬롯의 평균 합산 CCU","mean_total_ccu","명",count,state,false),
            metric(r,"ccu.gameMedian","포함 게임 평균 CCU의 중앙값","median_game_ccu","명",population,state,false),
            metric(r,"ccu.gameQ25","포함 게임 평균 CCU의 하위 사분위","q25_game_ccu","명",population,state,false),
            metric(r,"ccu.gameQ75","포함 게임 평균 CCU의 상위 사분위","q75_game_ccu","명",population,state,false),
            metric(r,"concentration.top1Percent","상위 한 게임의 CCU 비중","top1_share","%",total,"0".equals(total)?"ZERO_TOTAL":state,true),
            metric(r,"concentration.top3Percent","상위 세 게임의 CCU 비중","top3_share","%",total,"0".equals(total)?"ZERO_TOTAL":state,true),
            metric(r,"comparison.currentMean","비교 공통 슬롯의 현재 평균 합산 CCU","comparison_current_mean","명",pairedCount,comparison,false),
            metric(r,"comparison.previousMean","비교 공통 슬롯의 이전 평균 합산 CCU","comparison_previous_mean","명",pairedCount,comparison,false),
            metric(r,"comparison.changeAbsolute","같은 게임군·대응 슬롯의 CCU 증감","change_absolute","명",pairedCount,comparison,false),
            metric(r,"comparison.changePercent","같은 게임군·대응 슬롯의 CCU 증감률","change_percent","%",decimal(r,"comparison_previous_mean"),comparison,false),
            metric(r,"comparison.ascendingGamePercent","같은 비교 게임군의 상승 게임 비율","ascending_game_fraction","%",population,comparison,true));
        var limits=new ArrayList<String>();
        limits.add("현재 태그 소속을 고정해 서비스 카탈로그의 이번 포함 게임군을 비교합니다. 태그 전체·Steam 전체 시장이나 과거 당시 태그 소속을 복원한 결과가 아닙니다.");
        limits.add("태그는 복수 소속입니다. 태그별 합계를 다시 더하면 같은 게임이 중복될 수 있습니다.");
        limits.add("관측 충족률은 데이터 완전성 기준이며 통계적 신뢰도·이용자 대표성이 아닙니다. 대상·포함·제외 게임과 슬롯 수를 함께 확인합니다.");
        limits.add("CCU는 관측 시각의 활동 규모입니다. 고유 이용자·매출·전환·유지율·이탈률·인과효과로 해석하지 않습니다. KST 표시는 한국 이용자 구분이 아닙니다.");
        limits.add("현재 평균과 비교 전용 현재 평균은 사용한 슬롯이 다를 수 있습니다. 증감은 비교 전용 현재·이전 평균에서만 계산합니다.");
        limits.add("상대 위치는 동률을 포함한 누적 비율이며 성공 확률이나 순위가 아닙니다.");
        if(r.getArray("requested_app_ids")!=null)limits.add("이번 실행은 명시한 App ID로 제한한 게임군입니다. 태그의 모든 카탈로그 게임을 포함하지 않습니다.");
        return new View(state,r.getString("profile"),positive(r,"tag_id"),r.getString("tag_name"),Long.toString(positive(r,"run_id")),
            integer(r,"window_days"),integer(r,"slot_seconds"),new Window(instant(r,"window_from",false),instant(r,"window_to",false),instant(r,"previous_from",true)),
            instant(r,"as_of",false),instant(r,"membership_captured_at",false),r.getString("population"),r.getString("calculation_version"),
            decimal(r,"min_game_coverage"),decimal(r,"min_complete_slot_coverage"),coverage,comparison,metrics,List.of(),null,null,limits,null);
    }
    static Metric metric(ResultSet r,String id,String label,String field,String unit,String denominator,String reason,boolean ratio)throws SQLException{
        String value=decimal(r,field);
        if(value!=null&&ratio)value=plain(new BigDecimal(value).multiply(HUNDRED));
        return new Metric(id,label,value,unit,denominator,value==null?"UNAVAILABLE":"AVAILABLE",value==null?reason:null);
    }
    static String plain(BigDecimal value){
        String result=value.stripTrailingZeros().toPlainString();if(result.length()>128)throw invalid();return result;
    }
    private static String decimal(ResultSet r,String field)throws SQLException{
        String raw=r.getString(field);if(raw==null)return null;
        try{return plain(new BigDecimal(raw));}catch(NumberFormatException e){throw invalid();}
    }
    private static long positive(ResultSet r,String field)throws SQLException{long v=r.getLong(field);if(r.wasNull()||v<=0)throw invalid();return v;}
    private static long nonnegative(ResultSet r,String field)throws SQLException{long v=r.getLong(field);if(r.wasNull()||v<0)throw invalid();return v;}
    private static int integer(ResultSet r,String field)throws SQLException{long v=nonnegative(r,field);if(v>Integer.MAX_VALUE)throw invalid();return(int)v;}
    private static Instant instant(ResultSet r,String field,boolean nullable)throws SQLException{var v=r.getTimestamp(field);if(v==null&&!nullable)throw invalid();return v==null?null:v.toInstant();}
    private static DataRetrievalFailureException invalid(){return new DataRetrievalFailureException("Invalid persisted EDA result contract");}
}
