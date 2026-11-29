package com.youtopia.insights;

import com.youtopia.games.GameVideoRepository;
import com.youtopia.integration.IsolatedTestServices;
import com.youtopia.steam.repository.CcuRepository;
import com.youtopia.steam.repository.JdbcCcuRepository;
import java.sql.*;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.support.JdbcTransactionManager;
import static org.assertj.core.api.Assertions.*;

/** Owned synthetic PostgreSQL only: real source SQL, least-privilege role and read-only transactions. */
class InsightObservationIntegrationTest {
    private final String url=IsolatedTestServices.url("youtopia_test");
    private final Instant to=Instant.parse("2026-11-30T00:00:00Z"),from=to.minusSeconds(7*86400);
    private boolean ownedTable,ownedView;
    private final AtomicInteger readonlyChecks=new AtomicInteger();
    private InsightObservationService service;
    @BeforeEach void prepare()throws Exception {
        try(var c=DriverManager.getConnection(url,"postgres","");var s=c.createStatement()){
            s.execute("TRUNCATE collector.ccu_fixture");
            s.execute("INSERT INTO collector.ccu_fixture(observation_id,app_id,scheduled_at,observed_at,player_count) VALUES(810001,570,'2026-11-29 12:00:00Z','2026-11-29 12:00:01Z',321),(810002,570,'2026-11-29 13:00:00Z','2026-11-29 13:00:01Z',0),(810003,570,'2026-11-30 00:00:00Z','2026-11-30 00:00:00Z',999),(810004,570,'2026-11-29 14:00:00Z','2026-11-30 00:00:01Z',999)");
            s.execute("CREATE TABLE service.insight_observation_video_fixture(app_id bigint,video_id text,title text,published_at timestamptz,first_observed_at timestamptz,last_observed_at timestamptz)");ownedTable=true;
            s.execute("INSERT INTO service.insight_observation_video_fixture VALUES(570,'abcdefghijk','synthetic','2026-11-28 00:00:00Z','2026-11-29 12:00:00Z','2026-11-29 12:00:00Z'),(570,'bcdefghijkl','boundary','2026-11-30 00:00:00Z','2026-11-29 12:00:00Z','2026-11-29 12:00:00Z'),(570,'cdefghijklm','missing',null,'2026-11-29 12:00:00Z','2026-11-29 12:00:00Z'),(570,'defghijklmn','future discovery','2026-11-28 00:00:00Z','2026-11-30 00:00:01Z','2026-11-30 00:00:01Z')");
            s.execute("CREATE VIEW service.v_game_published_video AS SELECT * FROM service.insight_observation_video_fixture");ownedView=true;
            s.execute("GRANT SELECT ON service.v_game_published_video TO ytp_test_data_ro");
        }
        var ds=new DriverManagerDataSource(url,"ytp_test_data_ro","");var jdbc=new JdbcTemplate(ds);
        CcuRepository nativeCcu=new JdbcCcuRepository(jdbc);
        CcuRepository checkedCcu=(id,start,end)->{checkReadOnly(jdbc);return nativeCcu.findObservations(id,start,end);};
        var checkedVideo=new GameVideoRepository(jdbc){@Override public String status(){checkReadOnly(jdbc);return super.status();}};
        var beans=new StaticListableBeanFactory(Map.of("ccu",checkedCcu,"videos",checkedVideo));
        service=new InsightObservationService(beans.getBeanProvider(CcuRepository.class),beans.getBeanProvider(GameVideoRepository.class),new JdbcTransactionManager(ds));
    }
    private void checkReadOnly(JdbcTemplate jdbc){assertThat(jdbc.queryForObject("SHOW transaction_read_only",String.class)).isEqualTo("on");readonlyChecks.incrementAndGet();}
    @AfterEach void cleanup()throws Exception {
        try(var c=DriverManager.getConnection(url,"postgres","");var s=c.createStatement()){
            s.execute("GRANT SELECT(player_count) ON collector.v_steam_ccu_canonical TO ytp_test_data_ro");
            if(ownedView)s.execute("DROP VIEW service.v_game_published_video");
            if(ownedTable)s.execute("DROP TABLE service.insight_observation_video_fixture");
        }
    }
    private ReviewInsights.View view(){return new ReviewInsights.View("READY",570,"합성 게임",UUID.randomUUID(),"a".repeat(64),7,to,
        new ReviewInsights.Window(from,to),List.of(),"korean","EXPERIMENTAL","b".repeat(64),"v0.6",new ReviewInsights.Counts(1,1,1,0,0,0),List.of(),List.of(),List.of(),List.of(),"합성");}
    @Test void realSqlUsesFixedCutoffAndBothSourcesUseReadOnlyTransactions(){
        var facts=service.facts(view());
        assertThat(facts.metrics()).extracting(ReviewInsights.Metric::value).containsExactly(0L,321L,1L);
        assertThat(facts.sources()).extracting(InsightContext.SourceFact::state).containsExactly("READY","READY");
        assertThat(readonlyChecks).hasValue(2);
    }
    @Test void permissionFailureRollsBackItsTransactionBeforeTheOtherSourceIsRead()throws Exception {
        try(var c=DriverManager.getConnection(url,"postgres","");var s=c.createStatement()){s.execute("REVOKE SELECT(player_count) ON collector.v_steam_ccu_canonical FROM ytp_test_data_ro");}
        var facts=service.facts(view());
        assertThat(facts.sources()).extracting(InsightContext.SourceFact::state).containsExactly("SOURCE_UNAVAILABLE","READY");
        assertThat(facts.metrics()).extracting(ReviewInsights.Metric::id).containsExactly("youtube.publishedObservedVideos");
    }
    @Test void unavailableVideoPrivilegesDoNotTurnIntoZeroOrLoseCcu()throws Exception {
        try(var c=DriverManager.getConnection(url,"postgres","");var s=c.createStatement()){s.execute("REVOKE SELECT ON service.v_game_published_video FROM ytp_test_data_ro");}
        var facts=service.facts(view());
        assertThat(facts.sources()).extracting(InsightContext.SourceFact::state).containsExactly("READY","PERMISSION_UNCONFIRMED");
        assertThat(facts.metrics()).extracting(ReviewInsights.Metric::id).containsExactly("steam.ccu.lastObserved","steam.ccu.peakPeriod");
    }
}
