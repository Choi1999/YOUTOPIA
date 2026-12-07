import { Link } from "react-router-dom";
import { ApiError, serviceApi } from "./api";
import { EmptyState, Frame, number, StatePanel, time, useResource } from "./components";
import { marketInsightsApi, marketNumber, marketRatioPercent, type MarketScope } from "./marketInsightsApi";
import { reviewInsightsApi } from "./reviewInsightsApi";
import "./DashboardPage.css";

const states: Record<string, string> = {
  AVAILABLE: "조회 가능", READY: "게시 자료 확인", PARTIAL: "일부 게시 자료만 확인",
  EMPTY: "게시 자료 없음", NO_DATA: "게시된 분석 없음", NOT_ANALYZED: "분석 결과 미게시",
  NOT_CONFIGURED: "자료 연결 전", PENDING_CONTRACT: "조회 연결 준비 중",
  PERMISSION_UNCONFIRMED: "조회 권한 확인 필요", SOURCE_UNAVAILABLE: "원천 조회 불가",
  SNAPSHOT_INVALID: "게시 자료 검증 필요", NO_ELIGIBLE_GAMES: "관측 포함 게임 없음",
  INSUFFICIENT_COMPLETE_SLOTS: "공통 관측 부족",
};
const reviewKnown = new Set(["READY", "PARTIAL", "NO_DATA", "NOT_ANALYZED"]);
const catalogKnown = new Set(["AVAILABLE", "EMPTY"]);
const latest = (values: string[]) => values.sort((a, b) => Date.parse(b) - Date.parse(a))[0];

function latestScope(scopes: MarketScope[]) {
  return scopes.filter(scope => scope.state === "READY").sort((a, b) =>
    Date.parse(b.asOf) - Date.parse(a.asOf) || b.windowDays - a.windowDays
    || a.profile.localeCompare(b.profile) || a.tagId - b.tagId)[0];
}
function marketHref(scope: { profile: string; tagId: number; runId: string }) {
  return "/market-insights?" + new URLSearchParams({ profile: scope.profile, tagId: String(scope.tagId), runId: scope.runId });
}

export function DashboardPage() {
  const catalog = useResource("dashboard-games", async signal => {
    const result = await serviceApi.games(new URLSearchParams({ page: "0", size: "1" }), signal);
    if (!Number.isSafeInteger(result.page.totalElements) || result.page.totalElements < 0
        || !Number.isFinite(Date.parse(result.asOf))
        || result.dataStatus === "EMPTY" && result.page.totalElements !== 0
        || result.dataStatus === "AVAILABLE" && result.page.totalElements === 0) {
      throw new ApiError(0, "INVALID_RESPONSE");
    }
    return result;
  });
  const reviews = useResource("dashboard-reviews", signal => reviewInsightsApi.games(signal));
  const markets = useResource("dashboard-markets", signal => marketInsightsApi.scopes(signal));
  const scope = latestScope(markets.data?.scopes ?? []);
  const market = useResource("dashboard-market:" + (scope ? `${scope.profile}:${scope.tagId}:${scope.runId}` : "none"),
    signal => scope ? marketInsightsApi.view({ profile: scope.profile, tagId: scope.tagId, runId: scope.runId }, signal) : Promise.resolve(null));
  const recent = [...(reviewKnown.has(reviews.data?.state ?? "") ? reviews.data?.games ?? [] : [])]
    .sort((a, b) => Date.parse(b.asOf) - Date.parse(a.asOf) || a.appId - b.appId).slice(0, 3);
  const scopes = markets.data?.scopes ?? [];
  const mean = market.data?.metrics.find(metric => metric.id === "ccu.meanTotal");
  const view = market.data;

  return <Frame title="게임 활동 현황">
    <div className="overview-dashboard">
      <p className="overview-intro">현재 조회할 수 있는 게임 관측, 리뷰 분석, 태그 집계의 범위를 먼저 확인하세요.</p>
      <nav className="overview-shortcuts" aria-label="주요 분석 바로가기">
        <Link to="/games">게임 관측 찾아보기 <span>게임별 Steam·YouTube 자료와 관측 기간을 확인합니다.</span></Link>
        <Link to="/review-insights?days=7">최근 리뷰와 평가 살펴보기 <span>작성일 기준 리뷰 수와 게시된 모델 분석을 확인합니다.</span></Link>
        <Link to={scope ? marketHref(scope) : "/market-insights"}>태그 시장 비교하기 <span>고정된 게임군과 관측 시점의 CCU 집계를 확인합니다.</span></Link>
      </nav>

      <section aria-labelledby="overview-data-title">
        <h2 id="overview-data-title">서비스 데이터 연결 현황</h2>
        <div className="overview-catalogs">
          <article aria-label="카탈로그 등록 게임">
            <h3>카탈로그 등록 게임</h3>
            <StatePanel loading={catalog.loading} error={catalog.error} retry={catalog.retry} />
            {catalog.data && <>
              <strong className="overview-count">{catalogKnown.has(catalog.data.dataStatus) ? `${number(catalog.data.page.totalElements)}개` : "미확인"}</strong>
              <p>{states[catalog.data.dataStatus] ?? "자료 상태 미확인"}</p>
              <p>조회 조건을 적용하지 않은 서비스 목록의 게임 수입니다. 관측값이 없는 게임도 포함될 수 있으며 Steam 전체 게임 수를 뜻하지 않습니다.</p>
              <small>목록 조회 시각 {time(catalog.data.asOf)}</small>
            </>}
            <Link to="/games">게임 목록 보기 →</Link>
          </article>
          <article aria-label="리뷰 분석 게시 게임">
            <h3>리뷰 분석 게시 게임</h3>
            <StatePanel loading={reviews.loading} error={reviews.error} retry={reviews.retry} />
            {reviews.data && <>
              <strong className="overview-count">{reviewKnown.has(reviews.data.state) ? `${number(reviews.data.games.length)}개` : "미확인"}</strong>
              <p>{states[reviews.data.state] ?? "자료 상태 미확인"}</p>
              <p>목록에서 확인한 분석 게시 게임 수입니다. 확보한 일부 리뷰의 결과이며 전체 한국어 리뷰 수를 합산한 값이 아닙니다.</p>
              {reviews.data.games.length > 0 && <small>확인된 최신 분석 시각 {time(latest(reviews.data.games.map(game => game.asOf)))}</small>}
              {!reviewKnown.has(reviews.data.state) && <p>{reviews.data.message}</p>}
            </>}
            <Link to="/review-insights?days=7">리뷰 분석 목록 보기 →</Link>
          </article>
          <article aria-label="태그 집계 게시 범위">
            <h3>태그 집계 게시 범위</h3>
            <StatePanel loading={markets.loading} error={markets.error} retry={markets.retry} />
            {markets.data && <>
              <strong className="overview-count">{catalogKnown.has(markets.data.state) ? `${number(scopes.length)}개` : "미확인"}</strong>
              <p>{states[markets.data.state] ?? "자료 상태 미확인"}</p>
              {catalogKnown.has(markets.data.state) ? <dl className="overview-scope-counts">
                <div><dt>서로 다른 Steam 태그</dt><dd>{new Set(scopes.map(item => item.tagId)).size}개</dd></div>
                <div><dt>집계 설정</dt><dd>{new Set(scopes.map(item => item.profile)).size}개</dd></div>
                <div><dt>목록 내 고정 실행</dt><dd>{new Set(scopes.map(item => item.runId)).size}개</dd></div>
              </dl> : <p>{markets.data.message}</p>}
              <small>태그·집계 설정별 현재 게시 범위입니다. 전체 실행 이력이나 서로 겹치지 않는 게임군의 개수를 뜻하지 않습니다.</small>
            </>}
            <Link to="/market-insights">태그 집계 목록 보기 →</Link>
          </article>
        </div>
      </section>

      <section className="overview-market" aria-labelledby="overview-market-title">
        <h2 id="overview-market-title">가장 최근 기준일의 태그 관측</h2>
        {markets.loading ? <StatePanel loading /> : markets.error ? <p>태그 목록을 다시 조회하면 고정 집계 요약을 확인할 수 있습니다.</p> : !scope ?
          <EmptyState title="표시할 태그 관측 없음" message="현재 목록에 계산 가능한 태그 집계가 없습니다. 자료 없음과 관측값 0을 구분합니다." /> : <>
            <StatePanel loading={market.loading} error={market.error} retry={market.retry} />
            {view && <>
              <h3>{view.tagName} · {view.windowDays}일 고정 집계</h3>
              <p>기간 {time(view.window.from)} ~ {time(view.window.to)} 미만 · 집계 기준 {time(view.asOf)}</p>
              <p className="overview-note">목록에서 계산 가능하며 집계 기준일이 가장 최근인 한 범위입니다. 이 수치는 해당 태그의 포함 게임군에만 적용되며, 달력 주간·실시간 값·Steam 전체 시장 지표가 아닙니다.</p>
              {view.state === "READY" ? <>
                <div className="overview-facts" aria-label="선택 고정 집계 수치">
                  <div><span>{view.windowDays}일 평균 합산 CCU</span><strong>{mean?.state === "AVAILABLE" ? `${marketNumber(mean.value)}명` : "미제공"}</strong><small>포함 게임을 같은 관측 시점에 합산한 값의 평균</small></div>
                  <div><span>분석 포함 게임</span><strong>{number(view.coverage.eligibleGames)}개</strong><small>대상 {number(view.coverage.targetGames)}개 · 제외 {number(view.coverage.excludedGames)}개</small></div>
                  <div><span>공통 관측 충족률</span><strong>{marketRatioPercent(view.coverage.completeSlotCoverage)}</strong><small>{number(view.coverage.completeSlots)} / {number(view.coverage.expectedSlots)} 시점 · 수집 조건이며 신뢰도가 아닙니다.</small></div>
                </div>
                <p>설정 {view.profile} · 고정 실행 {view.runId}</p>
              </> : <p>{states[view.state] ?? "집계 조건을 확인할 수 없습니다."}</p>}
              <Link to={marketHref(view)}>이 고정 집계의 비교 게임과 이전 기간 확인 →</Link>
            </>}
          </>}
      </section>

      <section aria-labelledby="overview-review-title">
        <h2 id="overview-review-title">게시된 리뷰 분석에서 시작하기</h2>
        <p>게임별 작성 수는 해당 게임·기간에서 확인하세요. 아래 스냅샷의 리뷰 수는 서비스 전체의 최근 리뷰 수가 아닙니다.</p>
        {reviews.loading ? <StatePanel loading /> : reviews.error ? <p>리뷰 목록을 다시 조회하면 게시된 게임으로 이동할 수 있습니다.</p> : recent.length === 0 ?
          <EmptyState title="게시된 리뷰 분석 없음" message={reviewKnown.has(reviews.data?.state ?? "") ? "현재 목록에 표시할 리뷰 분석이 없습니다." : "리뷰 분석 자료가 아직 연결되지 않았거나 조회할 수 없습니다."} /> :
          <ul className="overview-review-list">{recent.map(game => <li key={game.appId}>
            <h3>{game.name}</h3>
            <p>해당 스냅샷 리뷰 {number(game.reviewCount)}개 · 실험 모델 분석</p>
            <small>분석 시각 {time(game.asOf)}</small>
            <Link to={"/review-insights?" + new URLSearchParams({ appId: String(game.appId), days: "7", snapshotId: game.snapshotId })}>최근 7일 리뷰 분석 →</Link>
            <Link to={`/games/steam:${game.appId}?days=7`}>리뷰 작성 수·게임 관측 →</Link>
          </li>)}</ul>}
      </section>
    </div>
  </Frame>;
}
