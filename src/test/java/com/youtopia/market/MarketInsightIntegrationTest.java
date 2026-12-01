package com.youtopia.market;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.integration.IsolatedTestServices;
import com.youtopia.steam.service.CcuRequestBudget;
import java.sql.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.support.JdbcTransactionManager;
import static com.youtopia.market.MarketInsights.*;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Real SQL and restricted result-view reader in owned disposable PostgreSQL. */
class MarketInsightIntegrationTest {
    private final String url=IsolatedTestServices.url("youtopia_test");
    private final Clock clock=Clock.fixed(Instant.parse("2026-12-01T00:00:00Z"),ZoneOffset.UTC);
    private final AtomicInteger readChecks=new AtomicInteger();
    private JdbcTemplate reader;private JdbcMarketRepository repository;private MarketInsightService service;
    @BeforeEach void setup()throws Exception{
        execute("TRUNCATE youtopia_eda.market_current_fixture,youtopia_eda.market_benchmark_fixture,youtopia_eda.market_summary_fixture");
        seed(1);
        var ds=new DriverManagerDataSource(url,"ytp_test_data_ro","");reader=new JdbcTemplate(ds);
        repository=new JdbcMarketRepository(reader){
            private void checked(){assertThat(reader.queryForObject("SHOW transaction_read_only",String.class)).isEqualTo("on");assertThat(reader.queryForObject("SHOW transaction_isolation",String.class)).isEqualTo("repeatable read");readChecks.incrementAndGet();}
            @Override public String state(){checked();return super.state();}
            @Override public List<Scope> scopes(){checked();return super.scopes();}
            @Override public Optional<View> snapshot(String profile,long tagId,String runId){checked();return super.snapshot(profile,tagId,runId);}
            @Override public List<Benchmark> benchmarks(String profile,long tagId,String runId){checked();return super.benchmarks(profile,tagId,runId);}
        };
        service=new MarketInsightService(true,repository,mock(CcuRequestBudget.class),new ObjectMapper().findAndRegisterModules(),clock,new JdbcTransactionManager(ds));
    }
    @AfterEach void cleanup()throws Exception{
        execute("GRANT SELECT ON youtopia_eda.v_tag_run_benchmarks TO ytp_test_data_ro");
        execute("TRUNCATE youtopia_eda.market_current_fixture,youtopia_eda.market_benchmark_fixture,youtopia_eda.market_summary_fixture");
    }
    private void execute(String sql)throws Exception{try(var c=DriverManager.getConnection(url,"postgres","");var s=c.createStatement()){s.execute(sql);}}
    private void seed(long run)throws Exception{
        execute("""
          INSERT INTO youtopia_eda.market_summary_fixture(profile,run_id,tag_id,tag_name,as_of,membership_captured_at,
           window_from,window_to,previous_from,compare_previous,target_games,eligible_games,excluded_games,
           complete_slots,complete_slot_coverage,state,mean_total_ccu,median_game_ccu,q25_game_ccu,q75_game_ccu,
           top1_share,top3_share,paired_slots,paired_slot_coverage,comparison_state,comparison_current_mean,
           comparison_previous_mean,change_absolute,change_percent,ascending_games,descending_games,unchanged_games,ascending_game_fraction)
          VALUES('market-test',%d,100,'합성 태그','2026-11-30T00:05:00Z','2026-11-30T00:06:00Z',
           '2026-11-23T00:00:00Z','2026-11-30T00:00:00Z','2026-11-16T00:00:00Z',true,2,2,0,
           168,1,'READY',40.5,20.25,15.1875,25.3125,0.75,1,168,1,'READY',40.5,50.625,-10.125,-20,0,2,0,0);
          INSERT INTO youtopia_eda.market_current_fixture(profile,tag_id,run_id)VALUES('market-test',100,%d)
           ON CONFLICT(profile,tag_id)DO UPDATE SET run_id=EXCLUDED.run_id;
          INSERT INTO youtopia_eda.market_benchmark_fixture(profile,run_id,tag_id,as_of,membership_captured_at,
           window_from,window_to,app_id,game_name,aligned_slots,aligned_mean_ccu,share_of_tag,benchmark_fraction,
           paired_slots,comparison_current_mean,comparison_previous_mean,change_absolute,change_percent)
          VALUES('market-test',%d,100,'2026-11-30T00:05:00Z','2026-11-30T00:06:00Z','2026-11-23T00:00:00Z','2026-11-30T00:00:00Z',
           1,'합성 작은 게임',168,10.125,0.25,0.5,168,10.125,12.65625,-2.53125,-20),
           ('market-test',%d,100,'2026-11-30T00:05:00Z','2026-11-30T00:06:00Z','2026-11-23T00:00:00Z','2026-11-30T00:00:00Z',
           2,'합성 큰 게임',168,30.375,0.75,1,168,30.375,37.96875,-7.59375,-20);
          """.formatted(run,run,run,run));
    }
    private static Metric metric(View v,String id){return v.metrics().stream().filter(m->m.id().equals(id)).findFirst().orElseThrow();}
    @Test void persistedDecimalFactsAndBenchmarksAreReadWithExactReadOnlyScope()throws Exception{
        var catalog=service.catalog();assertThat(catalog.state()).isEqualTo("AVAILABLE");assertThat(catalog.scopes()).hasSize(1);
        var value=service.view("market-test",100,"1",1L);
        assertThat(metric(value,"ccu.meanTotal").value()).isEqualTo("40.5");
        assertThat(metric(value,"concentration.top1Percent").value()).isEqualTo("75");
        assertThat(metric(value,"comparison.changeAbsolute").value()).isEqualTo("-10.125");
        assertThat(metric(value,"comparison.changePercent").value()).isEqualTo("-20");
        assertThat(value.benchmarks()).hasSize(2);assertThat(value.selectedGame().appId()).isEqualTo(1);
        assertThat(value.selectedGame().metrics().stream().filter(m->m.id().equals("game.mean")).findFirst().orElseThrow().value()).isEqualTo("10.125");
        assertThat(value.minGameCoverage()).isEqualTo("0.8");assertThat(value.contextDigest()).matches("[0-9a-f]{64}");assertThat(readChecks).hasValue(5);
        assertThatThrownBy(()->reader.queryForList("SELECT * FROM youtopia_eda.market_summary_fixture")).isInstanceOf(org.springframework.dao.DataAccessException.class);
    }
    @Test void oldImmutableRunStillLoadsAfterTheCurrentPointerMoves()throws Exception{
        var old=service.view("market-test",100,"1",1L);seed(2);
        assertThat(service.catalog().scopes().getFirst().runId()).isEqualTo("2");
        assertThat(service.view("market-test",100,null,null).runId()).isEqualTo("2");
        var restored=service.view("market-test",100,"1",1L);
        assertThat(restored.contextDigest()).isEqualTo(old.contextDigest());assertThat(restored.selectedGame()).isEqualTo(old.selectedGame());
    }
    @Test void aLargeRunIdentityIsNeverConvertedThroughJavascriptPrecision()throws Exception{
        seed(9007199254740993L);
        var value=service.view("market-test",100,"9007199254740993",null);
        assertThat(value.runId()).isEqualTo("9007199254740993");
        assertThat(new ObjectMapper().findAndRegisterModules().writeValueAsString(value)).contains("\"runId\":\"9007199254740993\"");
    }
    @Test void unavailableBenchmarkViewPrivilegeIsNotAnEmptyOrZeroResult()throws Exception{
        execute("REVOKE SELECT ON youtopia_eda.v_tag_run_benchmarks FROM ytp_test_data_ro");
        assertThat(service.catalog().state()).isEqualTo("PERMISSION_UNCONFIRMED");
        assertThatThrownBy(()->service.view("market-test",100,"1",null)).isInstanceOf(AccountProblem.class);
    }
    @Test void missingResultsAndMissingSelectedGameAreNotFound(){
        assertThatThrownBy(()->service.view("market-test",100,"999",null)).isInstanceOfSatisfying(AccountProblem.class,p->assertThat(p.status.value()).isEqualTo(404));
        assertThatThrownBy(()->service.view("market-test",100,"1",999L)).isInstanceOfSatisfying(AccountProblem.class,p->assertThat(p.status.value()).isEqualTo(404));
    }
    @Test void nonfinitePersistedNumericAndCoverageMismatchFailClosed()throws Exception{
        execute("UPDATE youtopia_eda.market_summary_fixture SET mean_total_ccu='NaN'::numeric WHERE run_id=1");
        assertThatThrownBy(()->service.view("market-test",100,"1",null)).isInstanceOfSatisfying(AccountProblem.class,p->assertThat(p.status.value()).isEqualTo(503));
        execute("UPDATE youtopia_eda.market_summary_fixture SET mean_total_ccu=40.5,complete_slot_coverage=0.5 WHERE run_id=1");
        assertThatThrownBy(()->service.view("market-test",100,"1",null)).isInstanceOfSatisfying(AccountProblem.class,p->assertThat(p.status.value()).isEqualTo(503));
    }
    @Test void actualPostgresqlFloatPercentilesAndLargeDecimalAveragesRemainAccepted()throws Exception{
        execute("""
          UPDATE youtopia_eda.market_benchmark_fixture SET
            aligned_mean_ccu=CASE app_id WHEN 1 THEN 9007199254740993.125::numeric ELSE 9007199254741003.375::numeric END,
            paired_slots=0,comparison_current_mean=NULL,comparison_previous_mean=NULL,change_absolute=NULL,change_percent=NULL;
          WITH metrics AS (
            SELECT sum(aligned_mean_ccu) AS total,
             percentile_cont(0.5)WITHIN GROUP(ORDER BY aligned_mean_ccu)::numeric AS median,
             percentile_cont(0.25)WITHIN GROUP(ORDER BY aligned_mean_ccu)::numeric AS q25,
             percentile_cont(0.75)WITHIN GROUP(ORDER BY aligned_mean_ccu)::numeric AS q75,
             max(aligned_mean_ccu)/sum(aligned_mean_ccu) AS top1
            FROM youtopia_eda.market_benchmark_fixture WHERE run_id=1
          ) UPDATE youtopia_eda.market_summary_fixture SET
            mean_total_ccu=metrics.total,median_game_ccu=metrics.median,q25_game_ccu=metrics.q25,q75_game_ccu=metrics.q75,
            top1_share=metrics.top1,top3_share=1,compare_previous=false,previous_from=NULL,
            paired_slots=0,paired_slot_coverage=0,comparison_state='NOT_REQUESTED',comparison_current_mean=NULL,
            comparison_previous_mean=NULL,change_absolute=NULL,change_percent=NULL,ascending_games=NULL,descending_games=NULL,
            unchanged_games=NULL,ascending_game_fraction=NULL FROM metrics WHERE run_id=1;
          UPDATE youtopia_eda.market_benchmark_fixture SET
            share_of_tag=aligned_mean_ccu/(SELECT mean_total_ccu FROM youtopia_eda.market_summary_fixture WHERE run_id=1),
            benchmark_fraction=CASE app_id WHEN 1 THEN 0.5::numeric ELSE 1::numeric END;
          """);
        var result=service.view("market-test",100,"1",1L);
        assertThat(metric(result,"ccu.meanTotal").value()).isEqualTo("18014398509481996.5");
        assertThat(result.selectedGame().metrics().stream().filter(m->m.id().equals("game.mean")).findFirst().orElseThrow().value()).isEqualTo("9007199254740993.125");
        assertThat(result.comparisonState()).isEqualTo("NOT_REQUESTED");
    }
}
