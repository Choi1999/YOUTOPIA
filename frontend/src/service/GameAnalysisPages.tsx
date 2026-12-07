import { Link, Navigate, NavLink, useLocation, useParams, useSearchParams } from "react-router-dom";
import { ApiError, serviceApi } from "./api";
import { EmptyState, Frame, StatePanel, useResource } from "./components";
import { periodSearch } from "./queryState";
import { usePageView } from "./Activity";
import { navigationState, reviewNavigationState } from "./insightNavigation";
import { uuid } from "./reviewInsightsApi";
import { GameKeywordsPanel } from "./GameKeywordsPage";
import { GameNewsPanel } from "./GameNewsPage";

const analyses = [
  ["steam", "Steam 분석 →"], ["youtube", "YouTube 관측 →"],
  ["reactions", "사용자 반응 →"], ["keywords", "키워드 분석 →"], ["events", "Steam 공지 →"],
] as const;
const titles = { reactions: "사용자 반응 분석", keywords: "키워드 분석", events: "Steam 게임 공지" };
const telemetry = { keywords: ["analysis.keyword", "KEYWORD"], events: ["analysis.event", "EVENT"] } as const;
const validSnapshot = (value: unknown): value is string => typeof value === "string" && value.length === 36 && uuid(value);
function steamAppId(gameId: string) {
  const match = /^steam:([1-9][0-9]{0,9})$/.exec(gameId);
  return match?.[0] === gameId && Number(match[1]) <= 4294967295 ? Number(match[1]) : null;
}

export function GameAnalysisLinks({ gameId, days }: { gameId: string; days: 7 | 30 }) {
  const location = useLocation();
  const appId = steamAppId(gameId);
  const routeState = navigationState(location.state);
  const params = new URLSearchParams(location.search);
  const snapshot = params.has("snapshotId") ? params.get("snapshotId")!
    : routeState.reviewAppId === appId ? routeState.reviewSnapshotId : undefined;
  const state = appId ? reviewNavigationState(routeState, appId, validSnapshot(snapshot) ? snapshot : undefined) : routeState;
  const review = new URLSearchParams({ appId: String(appId), days: String(days) });
  if (snapshot !== undefined) review.set("snapshotId", snapshot);
  return <nav className="game-pagination" aria-label="선택 게임 분석">
    {appId && <Link className="primary-action" state={state} to={"/review-insights?" + review}>리뷰 인사이트 →</Link>}
    {analyses.map(([path, title]) => <NavLink key={path} className="primary-action" state={state}
      to={"/games/" + gameId + "/" + path + periodSearch(location.search, days)}>{title}</NavLink>)}
  </nav>;
}

/** Historical reaction URLs resolve to the single source-backed review screen. */
export function GameAnalysisPage({ kind }: { kind: keyof typeof titles }) {
  const { gameId = "" } = useParams();
  const location = useLocation();
  const [params] = useSearchParams();
  const appId = steamAppId(gameId);
  const routeState = navigationState(location.state);
  if (!appId) return <Frame title={titles[kind]}>
    <EmptyState title="게임 주소를 확인해 주세요." message="유효한 Steam 게임 주소가 필요합니다.">
      <Link className="back-button" to="/games">게임 목록으로</Link>
    </EmptyState>
  </Frame>;
  if (kind === "reactions") {
    const target = new URLSearchParams({ appId: String(appId) });
    const days = params.getAll("days");
    if (days.length) days.forEach(value => target.append("days", value)); else target.set("days", "30");
    const snapshots = params.getAll("snapshotId");
    if (snapshots.length) snapshots.forEach(value => target.append("snapshotId", value));
    else if (routeState.reviewAppId === appId && routeState.reviewSnapshotId) target.set("snapshotId", routeState.reviewSnapshotId);
    return <Navigate replace to={"/review-insights?" + target} state={routeState} />;
  }
  return <SourceAnalysisPage kind={kind} gameId={gameId} appId={appId} />;
}

function SourceAnalysisPage({ kind, gameId, appId }: { kind: "keywords" | "events"; gameId: string; appId: number }) {
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const routeState = navigationState(location.state);
  const daysParam = params.get("days");
  const days: 7 | 30 = daysParam === "7" ? 7 : 30;
  const invalidDays = params.getAll("days").length > 1 || daysParam !== null && daysParam !== "7" && daysParam !== "30";
  const snapshot = params.has("snapshotId") ? params.get("snapshotId")!
    : routeState.reviewAppId === appId ? routeState.reviewSnapshotId : undefined;
  const invalidSnapshot = params.getAll("snapshotId").length > 1 || snapshot !== undefined && !validSnapshot(snapshot);
  const state = reviewNavigationState(routeState, appId, validSnapshot(snapshot) ? snapshot : undefined);
  const canQuery = !invalidDays && !invalidSnapshot;
  const context = useResource(`analysis-game:${gameId}:${canQuery}`, async signal => {
    if (!canQuery) return null;
    const value = await serviceApi.detail(gameId, signal);
    if (value?.game.gameId !== gameId || value.game.steamAppId !== appId) throw new ApiError(0, "INVALID_RESPONSE");
    return value;
  });
  // A visit records a screen, never a keyword/event selection or an inference run.
  usePageView(telemetry[kind][0], Boolean(context.data), context.data?.game.steamAppId, telemetry[kind][1]);

  function latest() {
    const next = new URLSearchParams(params);
    next.delete("snapshotId");
    setParams(next, { state: reviewNavigationState(routeState, appId) });
  }
  function selectTerm(term: string | null, pinned?: string) {
    const next = new URLSearchParams(params);
    if (term) next.set("keywordTerm", term); else next.delete("keywordTerm");
    if (validSnapshot(pinned)) next.set("snapshotId", pinned);
    setParams(next, { state: reviewNavigationState(routeState, appId, validSnapshot(pinned) ? pinned : snapshot) });
  }
  return <Frame title={(context.data ? context.data.game.name + " · " : "") + titles[kind]}>
    <Link className="back-button" to={"/games/" + gameId + periodSearch(location.search, days)} state={state}>← 게임 상세</Link>
    <GameAnalysisLinks gameId={gameId} days={days} />
    <div className="game-filters">
      <label>관측 기간<select value={invalidDays ? "" : days} onChange={event => {
        const next = new URLSearchParams(params);
        next.set("days", event.target.value);
        next.delete("videoDate"); next.delete("videoPage");
        setParams(next, { state });
      }}>
        {invalidDays && <option value="">7일 또는 30일 선택</option>}
        <option value="7">7일</option><option value="30">30일</option>
      </select></label>
    </div>
    {invalidDays && <p role="alert">7일 또는 30일을 선택해 주세요. 올바른 기간을 선택하기 전에는 자료를 조회하지 않습니다.</p>}
    {invalidSnapshot && <p role="alert">분석 묶음 주소가 올바르지 않습니다. <button onClick={latest}>최신 분석 자료 보기</button></p>}
    <StatePanel loading={canQuery && context.loading} error={context.error} retry={context.retry} />
    {context.data && <p className="chart-caption">선택 게임 · {context.data.game.name} · 관측 기간 {days}일. 자료마다 수집 범위와 기준 시각이 다를 수 있습니다.</p>}
    {canQuery && (kind === "keywords" ? <GameKeywordsPanel appId={appId} days={days} snapshotId={snapshot}
      term={params.get("keywordTerm")} onTermChange={selectTerm} /> : <GameNewsPanel appId={appId} days={days} />)}
  </Frame>;
}
