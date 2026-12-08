import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ApiError, errorText } from "./api";
import { EmptyState, Frame, number, StatePanel, time, useResource } from "./components";
import { useSession } from "./SessionProvider";
import { listNavigationState, marketNavigationState, navigationState } from "./insightNavigation";
import { MarketChangeSummary } from "./MarketChangeSummary";
import "./MarketInsights.css";
import {
  marketInsightsApi,
  marketNumber,
  marketRatioPercent,
  marketRun,
  type MarketAnswer,
  type MarketContextRequest,
  type MarketCoverage,
  type MarketMetric,
  type MarketPoint,
  type MarketPrepared,
  type MarketQuestion,
  type MarketRequest,
  type MarketView,
} from "./marketInsightsApi";

const fixedQuestions: { id: Exclude<MarketQuestion, "CUSTOM">; text: string }[] = [
  { id: "SUMMARY", text: "선택한 태그의 관측 규모와 분포를 설명해 주세요." },
  { id: "GROWTH", text: "같은 게임군과 대응 관측 시점의 이전 기간 비교를 설명해 주세요." },
  { id: "CONCENTRATION", text: "선택한 태그의 상위 게임 편중을 설명해 주세요." },
  { id: "BENCHMARK", text: "선택한 게임의 비교 게임군 내 위치를 설명해 주세요." },
];
const stateNames: Record<string, string> = {
  EMPTY: "게시된 태그 집계가 없습니다.",
  NOT_CONFIGURED: "태그 시장 분석이 아직 연결되지 않았습니다.",
  PENDING_CONTRACT: "태그 집계 조회가 준비되지 않았습니다.",
  PERMISSION_UNCONFIRMED: "태그 집계 조회 권한을 확인할 수 없습니다.",
  SOURCE_UNAVAILABLE: "태그 집계 자료를 조회할 수 없습니다.",
  NO_ELIGIBLE_GAMES: "관측 충족 조건을 만족한 게임이 없습니다.",
  INSUFFICIENT_COMPLETE_SLOTS: "같은 시각에 관측된 공통 자료가 부족합니다.",
};
const comparisonNames: Record<string, string> = {
  NOT_REQUESTED: "이전 기간 비교를 계산하지 않은 집계입니다.",
  NO_ELIGIBLE_GAMES: "비교할 게임군이 없습니다.",
  INSUFFICIENT_PAIRED_SLOTS: "양쪽 기간의 대응 관측 시점이 부족합니다.",
  ZERO_BASELINE: "이전 기간 평균이 실제 영이므로 증가율은 미제공입니다. 절대 증감은 확인할 수 있습니다.",
  READY: "동일 게임군과 대응 관측 시점으로 비교했습니다.",
};
const prepareReasons: Record<string, string> = {
  MARKET_STATISTICS_UNAVAILABLE: "이 질문에 필요한 시장 통계를 제공할 수 없습니다.",
  CONCENTRATION_UNAVAILABLE: "편중을 설명할 비중 지표가 없습니다. 실제 합산 CCU가 영인 경우에도 비중은 계산하지 않습니다.",
  COMPARISON_UNAVAILABLE: "이전 기간 비교가 준비되지 않아 변화에 관한 유료 답변을 요청하지 않습니다.",
  SELECTED_GAME_STATISTICS_UNAVAILABLE: "관측 지표가 있는 비교 게임을 먼저 선택해 주세요.",
};
const changedContext = (error: unknown) =>
  error instanceof ApiError && error.code !== "CHAT_REQUEST_IN_PROGRESS" &&
  (error.code === "MARKET_CONTEXT_CHANGED" || error.status === 409 || error.status === 404);
export function marketError(error: unknown) {
  if (error instanceof ApiError && error.code === "MARKET_BENCHMARK_NOT_FOUND") return "선택한 게임은 이 고정 집계의 비교 게임군에 없습니다. 같은 집계의 게임군 전체를 확인해 주세요.";
  if (changedContext(error)) return "선택한 집계 또는 질문의 자료가 달라졌습니다. 자료를 다시 선택해 주세요.";
  if (error instanceof ApiError && error.code === "INVALID_RESPONSE") return "서버 응답의 범위·수치·근거 연결을 확인할 수 없어 표시하지 않습니다.";
  if (error instanceof ApiError && error.code === "MARKET_FACTS_NOT_READY") return "질문에 필요한 실제 통계가 준비되지 않았습니다.";
  if (error instanceof ApiError && error.code === "MARKET_DATA_UNAVAILABLE") return "태그 집계가 연결되지 않았거나 조회할 수 없습니다.";
  return errorText(error);
}
function displayValue(value: string | null, unit = "") {
  if (marketNumber(value) === "미제공" || value === null) return "미제공";
  const negative = value.startsWith("-");
  const [whole, fraction = ""] = (negative ? value.slice(1) : value).split(".");
  const hundredths = BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0").slice(0, 2));
  const rounded = hundredths + (Number(fraction[2] ?? "0") >= 5 ? 1n : 0n);
  const suffix = unit === "%" ? "%" : unit ? " " + unit : "";
  if (rounded === 0n && /[1-9]/.test(whole + fraction)) {
    return negative ? "−(0.01" + suffix + " 미만)" : "0.01" + suffix + " 미만";
  }
  const decimal = (negative ? "-" : "") + rounded / 100n + "." + (rounded % 100n).toString().padStart(2, "0");
  return marketNumber(decimal) + suffix;
}
function metricValue(metric: MarketMetric, exact = false) {
  return metric.state === "AVAILABLE"
    ? exact
      ? marketNumber(metric.value) + (metric.unit === "%" ? "%" : metric.unit ? " " + metric.unit : "")
      : displayValue(metric.value, metric.unit)
    : "미제공";
}
function coveragePercent(value: string) {
  const exact = marketRatioPercent(value);
  return exact === "미제공" ? exact : displayValue(exact.slice(0, -1), "%");
}
function metricBasis(metric: MarketMetric, exact = false) {
  if (metric.denominator === null) return "해당 집계의 고정 범위 기준";
  const id = metric.id.replace(/^selected\./, "");
  const denominator = exact ? marketNumber(metric.denominator) : displayValue(metric.denominator);
  if (id.startsWith("concentration.") || id === "game.sharePercent") return "포함 게임군 평균 합산 CCU " + denominator + "명 기준";
  if (id.endsWith("changePercent")) return "이전 비교 평균 CCU " + denominator + "명 기준";
  if (["ccu.gameMedian", "ccu.gameQ25", "ccu.gameQ75", "comparison.ascendingGamePercent", "game.cumulativePercentile"].includes(id)) return "포함 게임 " + denominator + "개 기준";
  return "같은 관측 시점 " + denominator + "개 기준";
}
function Metrics({ metrics, label }: { metrics: MarketMetric[]; label: string }) {
  if (!metrics.length) return <EmptyState title={label} message="데이터 없음. 이 범위에 제공되는 통계가 없습니다. 자료 미제공을 0으로 표시하지 않습니다." />;
  return <section className="insight-metric-grid" aria-label={label}>
    {metrics.map(metric => <article className="insight-metric-card" key={metric.id} aria-label={metric.label}>
      <span>{metric.label}</span>
      <strong style={{ overflowWrap: "anywhere" }} title={metricValue(metric, true)}>{metricValue(metric)}</strong>
      <small>{metric.state === "AVAILABLE" ? metricBasis(metric) : "이 지표의 계산 조건을 충족하지 못했습니다."}</small>
    </article>)}
  </section>;
}
function questionMetrics(prepared: MarketPrepared) {
  const selected = ["selected.game.mean", "selected.game.cumulativePercentile", "selected.game.sharePercent", "selected.game.changePercent"];
  const ids = prepared.questionId === "BENCHMARK" || prepared.questionId === "CUSTOM" && prepared.appId !== null
    ? selected
    : prepared.questionId === "GROWTH"
      ? ["comparison.currentMean", "comparison.previousMean", "comparison.changePercent", "comparison.changeAbsolute"]
      : prepared.questionId === "CONCENTRATION"
        ? ["concentration.top1Percent", "concentration.top3Percent", "ccu.meanTotal", "ccu.gameMedian"]
        : ["ccu.meanTotal", "ccu.gameMedian", "concentration.top1Percent", "selected.game.mean"];
  const metrics = ids.flatMap(id => prepared.metrics.filter(metric => metric.id === id));
  return metrics.length ? metrics : prepared.metrics.slice(0, 4);
}
function metricAnchor(prefix: string, id: string) {
  return prefix + "-" + id;
}
function openDetails(target: HTMLElement) {
  let disclosure = target.closest("details");
  while (disclosure) {
    disclosure.open = true;
    disclosure = disclosure.parentElement?.closest("details") ?? null;
  }
}
function revealMetric(id: string) {
  const target = document.getElementById(id);
  if (target) openDetails(target);
  target?.focus({ preventScroll: true });
}
function MetricDetails({ metrics, prefix }: { metrics: MarketMetric[]; prefix: string }) {
  return <details className="market-context-details">
    <summary>전체 통계와 정밀값 보기 · {number(metrics.length)}개 지표</summary>
    <div className="review-table-scroll" tabIndex={0} role="region" aria-label="전체 통계 정밀값 가로 스크롤">
      <table>
        <caption className="sr-only">고정 집계의 반올림 전 수치와 계산 기준</caption>
        <thead><tr><th>지표</th><th>정밀값</th><th>계산 기준</th></tr></thead>
        <tbody>{metrics.map(metric => <tr key={metric.id} id={metricAnchor(prefix, metric.id)} tabIndex={-1}>
          <th scope="row">{metric.label}</th><td>{metricValue(metric, true)}</td>
          <td>{metric.state === "AVAILABLE" ? metricBasis(metric, true) : "이 지표의 계산 조건을 충족하지 못했습니다."}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </details>;
}
function Coverage({ coverage }: { coverage: MarketCoverage }) {
  return <section className="review-counts" aria-label="집계 범위와 관측 충족률">
    {[
      ["대상 게임", number(coverage.targetGames)],
      ["분석 포함 게임", number(coverage.eligibleGames)],
      ["제외 게임", number(coverage.excludedGames)],
      ["기대 관측 시점", number(coverage.expectedSlots)],
      ["공통 관측 시점", number(coverage.completeSlots)],
      ["공통 시점 충족률", coveragePercent(coverage.completeSlotCoverage)],
      ["기간 대응 시점", number(coverage.pairedSlots)],
      ["대응 시점 충족률", coveragePercent(coverage.pairedSlotCoverage)],
    ].map(([label, value]) => <div key={label}>
      <span>{label}</span><strong style={{ overflowWrap: "anywhere" }}>{value}</strong>
    </div>)}
  </section>;
}
function Points({ title, points, answer }: { title: string; points: MarketPoint[]; answer: MarketAnswer }) {
  return points.length ? <section className="review-answer-section">
    <h4>{title}</h4>
    <ul>{points.map((point, index) => <li key={index}>
      <p>{point.text}</p>
      {point.metricIds.map(id => {
        const metric = answer.metrics.find(item => item.id === id)!;
        const target = metricAnchor("market-source-" + answer.answerContextDigest, id);
        return <small className="review-reference" key={id}><a href={"#" + target} onClick={() => revealMetric(target)}>{metric.label}: {metricValue(metric)}</a></small>;
      })}
    </li>)}</ul>
  </section> : null;
}
function MarketChat({ view }: { view: MarketView }) {
  const location = useLocation();
  const session = useSession();
  const admin = session.status === "authenticated" && session.identity?.kind === "ADMIN";
  const hasStatistics = view.state === "READY" && view.metrics.some(metric => metric.id === "ccu.meanTotal" && metric.state === "AVAILABLE" && metric.value !== null);
  const canPrepare = admin && hasStatistics;
  const status = useResource("market-chat-status:" + canPrepare, signal => canPrepare ? marketInsightsApi.status(signal) : Promise.resolve(null));
  const [custom, setCustom] = useState("");
  const [prepared, setPrepared] = useState<MarketPrepared | null>(null);
  const [request, setRequest] = useState<MarketRequest | null>(null);
  const [answer, setAnswer] = useState<MarketAnswer | null>(null);
  const [busy, setBusy] = useState<"prepare" | "answer" | null>(null);
  const [error, setError] = useState("");
  const [unknown, setUnknown] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const epoch = useRef(0);
  const inFlight = useRef(false);
  const answerCard = useRef<HTMLElement | null>(null);
  const focusedAnswer = useRef<string | null>(null);
  useEffect(() => {
    if (!answer || focusedAnswer.current === answer.requestId || !answerCard.current) return;
    focusedAnswer.current = answer.requestId;
    answerCard.current.focus({ preventScroll: true });
    answerCard.current.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [answer]);
  useLayoutEffect(() => () => {
    ++epoch.current;
    pending.current?.abort();
  }, []);
  function invalidate() {
    ++epoch.current;
    pending.current?.abort();
    inFlight.current = false;
    setBusy(null);
    setPrepared(null);
    setRequest(null);
    setAnswer(null);
    setError("");
    setUnknown(false);
  }
  async function prepare(questionId: MarketQuestion) {
    const text = custom.trim();
    if (!canPrepare || inFlight.current || questionId === "CUSTOM" && (!text || Array.from(text).length > 400)) return;
    invalidate();
    const version = epoch.current;
    const cancel = new AbortController();
    pending.current = cancel;
    inFlight.current = true;
    setBusy("prepare");
    const input: MarketContextRequest = {
      profile: view.profile,
      tagId: view.tagId,
      runId: view.runId,
      ...(view.selectedAppId ? { appId: view.selectedAppId } : {}),
      contextDigest: view.contextDigest,
      questionId,
      ...(questionId === "CUSTOM" ? { text } : {}),
    };
    try {
      const context = await marketInsightsApi.context(input, view, session.identity!.id, cancel.signal);
      if (version !== epoch.current || cancel.signal.aborted) return;
      setPrepared(context);
      setRequest({ ...input, requestId: crypto.randomUUID(), answerContextDigest: context.answerContextDigest });
    } catch (failure) {
      if (version === epoch.current && !cancel.signal.aborted) setError(marketError(failure) + " 유료 답변 요청은 시작하지 않았습니다.");
    } finally {
      if (version === epoch.current && !cancel.signal.aborted) {
        inFlight.current = false;
        setBusy(null);
      }
    }
  }
  async function askPaid() {
    if (!canPrepare || !prepared?.answerable || !request || !status.data?.available || inFlight.current) return;
    const version = epoch.current;
    const cancel = new AbortController();
    pending.current = cancel;
    inFlight.current = true;
    setBusy("answer");
    setError("");
    try {
      const result = await marketInsightsApi.answer(request, prepared, session.identity!.id, cancel.signal);
      if (version !== epoch.current || cancel.signal.aborted) return;
      setAnswer(result);
      setUnknown(false);
    } catch (failure) {
      if (version !== epoch.current || cancel.signal.aborted) return;
      const ambiguous = failure instanceof ApiError && (failure.status === 0 || failure.code === "CHAT_REQUEST_IN_PROGRESS");
      setUnknown(ambiguous);
      setError(marketError(failure) + (ambiguous ? " 처리 결과 미확인: 자동 재전송하지 않습니다." : " 자동 재시도하지 않습니다."));
      if (changedContext(failure)) {
        setPrepared(null);
        setRequest(null);
      }
    } finally {
      if (version === epoch.current && !cancel.signal.aborted) {
        inFlight.current = false;
        setBusy(null);
      }
    }
  }
  return <section className="trend-chart-panel review-chat" aria-labelledby="market-chat-title">
    <h2 id="market-chat-title">태그 시장 인사이트 도우미</h2>
    <p>선택한 집계와 비교 게임의 실제 수치로 관측·해석·검토할 방향을 설명합니다. 시장 통계 질문에는 리뷰 원문이 없어도 답할 수 있습니다.</p>
    <p className="chart-caption">자료 준비는 무료입니다. 준비된 범위를 확인한 다음 유료 답변을 직접 요청합니다. 계산된 수치는 서버 자료로 표시하고, 모델이 새로운 통계나 원인을 만들어 채우지 않습니다.</p>
    {!hasStatistics && <EmptyState title="질문 근거 데이터 없음" message="선택한 범위에 답변의 근거로 사용할 시장 통계가 없습니다. 다른 태그·집계 조건을 선택해 주세요. 자료 준비와 유료 답변은 요청하지 않습니다." />}
    {!admin ? <p role="status">질문은 관리자 시연 계정에서 이용할 수 있습니다. <Link to="/admin/login" state={{ from: "/market-insights?" + new URLSearchParams({ profile: view.profile, tagId: String(view.tagId), runId: view.runId, ...(view.selectedAppId ? { appId: String(view.selectedAppId) } : {}) }), loginReturnState: navigationState(location.state) }}>관리자 로그인</Link></p> : hasStatistics ? <>
      <p role="status">{status.loading ? "유료 호출 상태 확인 중 · 무료 자료 준비는 이용할 수 있습니다." : status.error ? marketError(status.error) : status.data?.message ?? "유료 호출 상태 미확인"}</p>
      <button className="back-button" disabled={status.loading || busy !== null} onClick={status.retry}>호출 상태 다시 확인</button>
    </> : null}
    <section className="market-question-scope" aria-label="현재 질문 대상">
      <p><strong>질문 대상</strong> · {view.tagName} · {view.selectedGame?.gameName ?? "이번 포함 게임군 전체"} · {view.windowDays}일 고정 관측</p>
      <p>{view.selectedGame ? "‘이 게임’은 위에 표시한 선택 게임을 뜻합니다." : "특정 게임을 질문하려면 비교 게임을 먼저 선택해 주세요. 현재 질문은 포함 게임군 전체를 대상으로 합니다."}</p>
      <a href="#market-game-selection" onClick={event => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        revealMetric("market-game-selection");
        document.getElementById("market-game-selection")?.scrollIntoView?.({ block: "center" });
      }}>질문 대상 바꾸기</a>
    </section>
    <div className="chat-fixed-questions" role="group" aria-label="태그 시장 분석 질문">
      {(status.data?.questions.length ? status.data.questions : fixedQuestions).map(question => <button key={question.id} disabled={!canPrepare || busy !== null} onClick={() => { void prepare(question.id); }}>{question.text}</button>)}
    </div>
    <form onSubmit={event => { event.preventDefault(); void prepare("CUSTOM"); }}>
      <label htmlFor="market-custom-question">선택한 태그 통계에 질문하기</label>
      <textarea id="market-custom-question" rows={3} maxLength={800} value={custom} disabled={!canPrepare} placeholder="예: 평균과 중앙값, 상위 게임 비중을 함께 보면 무엇을 확인할 수 있나요?" onChange={event => {
        invalidate();
        setCustom(event.target.value);
      }} />
      <div className="review-question-footer">
        <small>{Array.from(custom).length}/400자</small>
        <button className="primary-action" disabled={!canPrepare || busy !== null || !custom.trim() || Array.from(custom.trim()).length > 400}>질문 자료 무료 준비</button>
      </div>
    </form>
    <div aria-live="polite" aria-busy={busy !== null}>
      {busy === "prepare" && <p role="status">고정된 집계에서 질문에 필요한 통계를 준비하고 있습니다.</p>}
      {busy === "answer" && <p role="status">확인한 통계로 답변을 기다리고 있습니다.</p>}
      {error && <p role="alert">{error}</p>}
      {answer && <article className="review-turns" ref={answerCard} tabIndex={-1} aria-labelledby="market-answer-title">
        <p role="status">답변 생성 완료 · 분석 내용을 확인해 주세요.</p>
        <h3 id="market-answer-title">선택한 자료에 대한 답변</h3>
        <p className="chart-caption">{view.tagName} · {view.selectedGame?.gameName ?? "이번 포함 게임군 전체"} · {view.windowDays}일 고정 관측</p>
        <p><strong>질문</strong> · {answer.questionText}</p>
        <p className="review-answer-summary">{answer.summary}</p>
        <Points title="관측 결과" points={answer.observations} answer={answer} />
        <Points title="해석" points={answer.interpretations} answer={answer} />
        <Points title="원인 후보 · 추가 확인 필요" points={answer.causeCandidates} answer={answer} />
        <Points title="검토할 방향" points={answer.recommendations} answer={answer} />
        {answer.limitations.length > 0 && <details className="market-context-details">
          <summary>답변의 한계와 해석 기준</summary>
          <ul>{[...new Set(answer.limitations)].map(item => <li key={item}>{item}</li>)}</ul>
        </details>}
        {answer.replayed && <p>같은 요청에 저장된 답변입니다.</p>}
      </article>}
      {prepared && <section className="review-question-sources" aria-label="질문에 준비된 통계">
        <h3>{prepared.questionText}</h3>
        {prepared.answerable ? <p role="status">{answer || busy === "answer" || unknown ? "이 질문에 확인한 고정 통계입니다." : "질문 자료 준비 완료 · 유료 답변은 아직 요청하지 않았습니다."}</p> : <EmptyState title="질문 근거 데이터 없음" message={prepareReasons[prepared.reason] ?? "이 질문에 필요한 계산 조건을 충족하지 못했습니다."} />}
        <p className="chart-caption">고정 실행 {prepared.runId} · {time(prepared.window.from)} ~ {time(prepared.window.to)} 미만</p>
        {view.selectedGame && <p><strong>{view.selectedGame.gameName}</strong> · 포함 게임 {number(prepared.coverage.eligibleGames)}개 / 대상 {number(prepared.coverage.targetGames)}개 · 공통 {number(prepared.coverage.completeSlots)}개 / 대응 {number(prepared.coverage.pairedSlots)}개 관측 시점</p>}
        {!answer && prepared.answerable && <>
          {unknown && <p className="chart-caption">같은 요청 ID로 확인합니다. 최초 요청이 서버에 도착하지 않았다면 이 수동 확인이 첫 유료 호출을 시작할 수 있습니다.</p>}
          <button className="primary-action" disabled={busy !== null || !status.data?.available} onClick={() => { void askPaid(); }}>{unknown ? "동일 요청으로 다시 확인" : "준비된 통계로 유료 답변 요청"}</button>
          {!status.data?.available && <p className="chart-caption">현재 유료 호출을 사용할 수 없습니다. 호출 상태를 확인해도 자동으로 답변을 요청하지 않습니다.</p>}
        </>}
        <details className="market-context-details">
          <summary>질문에 사용한 통계 자세히</summary>
          <Metrics metrics={questionMetrics(prepared)} label="준비된 질문의 핵심 통계" />
          <p className="chart-caption">수치는 소수 둘째 자리까지 반올림해 표시합니다. 포함 게임군의 고정 관측이며 전체 시장이나 매출을 나타내지 않습니다. 변화율은 대응 시점 기준이며 지속 추세나 원인을 뜻하지 않습니다.</p>
          <MetricDetails metrics={prepared.metrics} prefix={"market-source-" + prepared.answerContextDigest} />
          {prepared.limitations.some(item => !view.limitations.includes(item)) && <details className="market-context-details">
            <summary>이 질문의 추가 해석 기준</summary>
            <ul className="chart-caption">{[...new Set(prepared.limitations)].filter(item => !view.limitations.includes(item)).map(item => <li key={item}>{item}</li>)}</ul>
          </details>}
        </details>
      </section>}
    </div>
    <p className="chart-caption">태그·집계 조건·고정 실행·비교 게임·계정·질문을 바꾸면 이전 문맥을 폐기합니다. 기존 리뷰 분석은 별도의 원문 근거를 확인하는 경로입니다.</p>
  </section>;
}
function MarketDetails({ view }: { view: MarketView }) {
  const location = useLocation();
  const session = useSession();
  const supportedPeriod = view.windowDays === 7 || view.windowDays === 30;
  const ownerKey = [session.status, session.identity?.id, session.identity?.authVersion, session.identity?.adminGeneration, session.generation].join(":");
  return <>
    <section className="market-insight-workspace" aria-labelledby="market-workspace-title" onClickCapture={event => {
      const link = (event.target as Element).closest<HTMLAnchorElement>('a[href^="#market-"]');
      if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = document.getElementById(link.hash.slice(1));
      if (target) openDetails(target);
    }}>
      <h2 id="market-workspace-title">시장 인사이트</h2>
      <h3>{view.tagName} · {view.windowDays}일 고정 관측</h3>
      <p>{time(view.window.from)} ~ {time(view.window.to)} 미만</p>
      <MarketChangeSummary view={view} format={displayValue} />
      <MarketChat key={ownerKey + ":" + view.contextDigest} view={view} />
    </section>
    <details className="trend-chart-panel market-raw-data" key={view.contextDigest}>
      <summary>집계 자료 자세히</summary>
    <section className="trend-chart-panel" id="market-distribution" tabIndex={-1}>
      <h2>규모와 분포</h2>
      <p className="chart-caption">관측 기준 {time(view.asOf)} · 태그 소속 확인 {time(view.membershipCapturedAt)}</p>
      <p className="chart-caption">표시된 시작·종료 시각 사이의 연속 {view.windowDays}일을 집계한 저장 자료입니다. 달력 주간이나 현재 시각 기준의 실시간 값과 구분합니다.</p>
      <div id="market-coverage" tabIndex={-1}><Coverage coverage={view.coverage} /></div>
      <p className="chart-caption">태그 소속 확인 시점에 속한 게임 중 관측 조건을 만족한 게임군입니다. Steam 전체나 이 태그의 모든 게임을 대표하지 않습니다. 개별 게임 관측 기준 {coveragePercent(view.minGameCoverage)}, 공통 시각 기준 {coveragePercent(view.minCompleteSlotCoverage)}는 수집 충족 조건이며 통계적 신뢰도가 아닙니다.</p>
      {view.state !== "READY" && <EmptyState title={stateNames[view.state]} message="이 집계 범위의 분석 데이터 없음. 관측 조건을 충족한 자료가 준비되면 표시합니다. 부족한 자료를 영으로 표시하지 않습니다." />}
      <Metrics metrics={view.metrics.filter(metric => !metric.id.startsWith("comparison."))} label="태그 규모와 분포" />
    </section>
    <section className="trend-chart-panel" id="market-comparison" tabIndex={-1}>
      <h2>이전 기간과 비교</h2>
      <p>{comparisonNames[view.comparisonState] ?? "비교 상태를 확인해 주세요."}</p>
      {view.window.previousFrom && <p className="chart-caption">이전 범위 {time(view.window.previousFrom)} ~ {time(view.window.from)} 미만</p>}
      <p className="chart-caption">같은 게임군에서 양쪽 기간의 대응 시각이 모두 있는 자료만 비교합니다. 비교 전용 현재 평균은 위 현재 기간 평균과 다를 수 있습니다.</p>
      <p className="chart-caption">비교는 표시된 두 기간에 한정됩니다. 여러 주에 걸친 상승·하락 추세를 보여주는 시계열은 아닙니다.</p>
      <Metrics metrics={view.metrics.filter(metric => metric.id.startsWith("comparison."))} label="같은 게임군의 기간 비교" />
    </section>
    <section className="trend-chart-panel" id="market-benchmarks" tabIndex={-1}>
      <h2>비교 게임군의 관측 위치</h2>
      <p className="chart-caption">상대 위치는 같은 게임군에서 해당 게임 이하의 평균값 비율이며 동률을 포함합니다. 성공 확률이나 전체 Steam 순위가 아닙니다. 표시는 관측 포함 게임군 기준입니다.</p>
      {view.benchmarks.length ? <div className="review-table-scroll" tabIndex={0} role="region" aria-label="태그 비교 게임 통계 가로 스크롤">
        <table>
          <caption className="sr-only">같은 관측 시점의 게임별 평균과 비중</caption>
          <thead><tr><th>게임</th><th>같은 시점 평균 CCU</th><th>게임군 내 CCU 비중</th><th>동률 포함 누적 위치</th><th>비교 증감률</th></tr></thead>
          <tbody>{view.benchmarks.map(game => {
            const value = (id: string) => {
              const metric = game.metrics.find(item => item.id === id);
              return metric ? metricValue(metric) : "미제공";
            };
            return <tr key={game.appId}>
              <th scope="row">{supportedPeriod
                ? <Link to={"/games/steam:" + game.appId + "?days=" + view.windowDays} state={marketNavigationState(location.state, view, game.appId)}>{game.gameName}</Link>
                : <>{game.gameName}<br />{[7, 30].map(days => <span key={days}><Link to={"/games/steam:" + game.appId + "?days=" + days} state={marketNavigationState(location.state, view, game.appId)}>{days}일 게임 관측</Link>{" "}</span>)}</>}{view.selectedAppId === game.appId && <span> · 선택 게임</span>}</th>
              <td>{value("game.mean")}</td>
              <td>{value("game.sharePercent")}</td>
              <td>{value("game.cumulativePercentile")}</td>
              <td>{value("game.changePercent")}</td>
            </tr>;
          })}</tbody>
        </table>
      </div> : <EmptyState title="비교 게임 데이터 없음" message="관측 충족 조건을 만족한 비교 게임이 없습니다." />}
      {view.selectedGame && <>
        <h3 id="market-selected-game" tabIndex={-1}>{view.selectedGame.gameName} · 선택 게임 통계</h3>
        <Metrics metrics={view.selectedGame.metrics} label="선택한 비교 게임의 실제 통계" />
        {supportedPeriod
          ? <Link to={"/review-insights?appId=" + view.selectedGame.appId + "&days=" + view.windowDays} state={marketNavigationState(location.state, view, view.selectedGame.appId)}>이 게임의 별도 리뷰 분석 확인</Link>
          : <div className="game-pagination">{[7, 30].map(days => <Link key={days} to={"/review-insights?appId=" + view.selectedGame!.appId + "&days=" + days} state={marketNavigationState(location.state, view, view.selectedGame!.appId)}>{days}일 리뷰 분석 확인</Link>)}</div>}
      </>}
      <p className="chart-caption">게임 관측과 리뷰 분석은 7일·30일 자료를 제공합니다.{!supportedPeriod && " 이 " + view.windowDays + "일 고정 집계와 제공 기간이 다릅니다."} 리뷰는 별도의 분석 묶음이므로 기간 길이가 같아도 시작·종료 시각이 같다는 뜻은 아닙니다.</p>
    </section>
    <section className="trend-chart-panel">
      <details>
        <summary>집계 범위와 해석 기준</summary>
        <ul>{[...new Set(view.limitations)].map(item => <li key={item}>{item}</li>)}</ul>
        <p>CCU는 같은 시각의 접속 규모이며 고유 이용자·판매량·매출·유지율이 아닙니다. 한 게임이 여러 태그에 속하므로 태그별 합계를 다시 더하지 않습니다.</p>
      </details>
      <details>
        <summary>고정 집계 정보</summary>
        <dl>
          <dt>집계 조건</dt><dd>{view.profile}</dd>
          <dt>실행 ID</dt><dd>{view.runId}</dd>
          <dt>수집 간격</dt><dd>{number(view.slotSeconds)}초</dd>
          <dt>계산 버전</dt><dd>{view.calculationVersion}</dd>
          <dt>모집단</dt><dd>{view.population}</dd>
        </dl>
      </details>
    </section>
    </details>
  </>;
}
export function MarketInsightsPage() {
  const location = useLocation();
  const routeState = navigationState(location.state);
  const [params, setParams] = useSearchParams();
  const catalog = useResource("market-scopes", signal => marketInsightsApi.scopes(signal));
  const scopes = catalog.data?.scopes ?? [];
  const profileParam = params.get("profile");
  const tagParam = params.get("tagId");
  const preferredScope = scopes.find(scope => scope.state === "READY") ?? scopes[0];
  const profile = profileParam ?? preferredScope?.profile ?? "";
  const profileScopes = scopes.filter(scope => scope.profile === profile);
  const preferredTag = profileScopes.find(scope => scope.state === "READY") ?? profileScopes[0];
  const tagRaw = tagParam ?? String(preferredTag?.tagId ?? "");
  const tagId = /^[1-9][0-9]{0,9}$/.test(tagRaw) && Number(tagRaw) <= 4294967295 ? Number(tagRaw) : null;
  const currentScope = profileScopes.find(scope => scope.tagId === tagId);
  const requestedRun = params.get("runId") ?? currentScope?.runId;
  const appRaw = params.get("appId");
  const selectedApp = appRaw !== null && /^[1-9][0-9]{0,9}$/.test(appRaw) && Number(appRaw) <= 4294967295 ? Number(appRaw) : undefined;
  const invalidParameters = !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(profile) || !tagId ||
    requestedRun !== undefined && !marketRun(requestedRun) || appRaw !== null && selectedApp === undefined;
  const [runInput, setRunInput] = useState(requestedRun ?? "");
  useEffect(() => setRunInput(requestedRun ?? ""), [requestedRun]);
  const selection = {
    profile,
    tagId: tagId ?? 0,
    ...(requestedRun ? { runId: requestedRun } : {}),
    ...(selectedApp ? { appId: selectedApp } : {}),
  };
  // A valid-looking URL must not start detail requests before the source catalog
  // is available. Explicit archived runs remain readable when the current list is empty.
  const catalogReady = catalog.data?.state === "AVAILABLE" || catalog.data?.state === "EMPTY" && params.has("runId");
  const canQueryView = catalogReady && !invalidParameters;
  const view = useResource("market-view:" + canQueryView + ":" + profile + ":" + tagRaw + ":" + (requestedRun ?? "") + ":" + (appRaw ?? ""),
    signal => canQueryView ? marketInsightsApi.view(selection, signal) : Promise.resolve(null));
  function changeScope(nextProfile: string, nextTag: string) {
    const next = new URLSearchParams({ profile: nextProfile, tagId: nextTag });
    setParams(next, { state: listNavigationState(routeState) });
  }
  function latest() {
    const next = new URLSearchParams(params);
    next.delete("runId");
    setParams(next, { state: routeState });
    catalog.retry();
    view.retry();
  }
  function wholeRun() {
    const next = new URLSearchParams(params);
    next.set("profile", profile);
    next.set("tagId", String(tagId));
    if (requestedRun) next.set("runId", requestedRun);
    next.delete("appId");
    setParams(next, { state: routeState });
  }
  const profiles = [...new Set(scopes.map(scope => scope.profile))];
  return <Frame title="태그 시장 분석">
    <p>Steam 태그를 기준으로 관측된 게임군의 활동 규모·분포·편중·변화를 비교합니다. 저장된 집계 결과를 읽으며 화면에서 원천 전체 이력을 재계산하지 않습니다.</p>
    <nav className="game-pagination" aria-label="관련 분석 자료">
      <Link to={routeState.returnTo ?? "/games"} state={listNavigationState(routeState)}>게임 목록으로</Link>
      <Link to="/review-insights" state={listNavigationState(routeState)}>리뷰 분석 게임 선택</Link>
    </nav>
    <form className="game-filters review-insight-filters" onSubmit={event => event.preventDefault()}>
      <label>집계 조건
        <select value={profile} disabled={catalog.loading || !scopes.length} onChange={event => {
          const options = scopes.filter(scope => scope.profile === event.target.value);
          const target = options.find(scope => scope.state === "READY") ?? options[0];
          if (target) changeScope(target.profile, String(target.tagId));
        }}>
          {!profile && <option value="">집계 조건 선택</option>}
          {profile && !profiles.includes(profile) && <option value={profile}>현재 목록에 없는 조건 · {profile}</option>}
          {profiles.map(item => <option key={item} value={item}>{scopes.find(scope => scope.profile === item)?.windowDays}일 관측 · {item}</option>)}
        </select>
      </label>
      <label>Steam 태그
        <select value={tagId ?? ""} disabled={catalog.loading || !profileScopes.length} onChange={event => changeScope(profile, event.target.value)}>
          {!tagId && <option value="">태그 선택</option>}
          {tagId && !currentScope && <option value={tagId}>{view.data?.tagName ?? "현재 목록에 없는 태그"}</option>}
          {profileScopes.map(scope => <option key={scope.tagId} value={scope.tagId}>{scope.tagName} · {scope.windowDays}일 · {scope.state === "READY" ? "분석 가능" : scope.state === "NO_ELIGIBLE_GAMES" ? "관측 포함 게임 없음" : "공통 관측 부족"}</option>)}
        </select>
      </label>
      <label>비교 게임
        <select id="market-game-selection" value={selectedApp ?? ""} disabled={!view.data?.benchmarks.length} onChange={event => {
          const next = new URLSearchParams(params);
          next.set("profile", profile);
          next.set("tagId", String(tagId));
          if (view.data) next.set("runId", view.data.runId);
          if (event.target.value) next.set("appId", event.target.value);
          else next.delete("appId");
          setParams(next, { state: routeState });
        }}>
          <option value="">이번 포함 게임군 전체 보기</option>
          {selectedApp && !view.data?.benchmarks.some(game => game.appId === selectedApp) && <option value={selectedApp}>선택한 게임</option>}
          {view.data?.benchmarks.map(game => <option key={game.appId} value={game.appId}>{game.gameName}</option>)}
        </select>
      </label>
      <button className="back-button" type="button" onClick={latest} disabled={catalog.loading || view.loading}>최신 게시 자료 확인</button>
    </form>
    <details className="market-run-selection">
    <summary>고정 실행 선택</summary>
    <form className="game-filters" onSubmit={event => {
      event.preventDefault();
      if (marketRun(runInput) && tagId) {
        const next = new URLSearchParams(params);
        next.set("profile", profile);
        next.set("tagId", String(tagId));
        next.set("runId", runInput);
        setParams(next, { state: routeState });
      }
    }}>
      <label>고정 실행 ID
        <input value={runInput} disabled={!catalogReady} inputMode="numeric" maxLength={19} onChange={event => setRunInput(event.target.value)} />
      </label>
      <button className="back-button" disabled={!catalogReady || !tagId || !marketRun(runInput)}>이 실행 조회</button>
    </form>
    </details>
    <StatePanel loading={catalog.loading} error={catalog.error} retry={catalog.retry} />
    {catalog.data && catalog.data.state !== "AVAILABLE" && (["EMPTY", "NOT_CONFIGURED", "PENDING_CONTRACT"].includes(catalog.data.state)
      ? <EmptyState title={stateNames[catalog.data.state]} message="태그 집계 데이터 없음. 자료가 준비되면 같은 화면에서 조건과 태그를 선택할 수 있습니다.">
        <p>{catalog.data.message}</p>
      </EmptyState>
      : <section className="trend-chart-panel" role="alert">
        <h2>{stateNames[catalog.data.state] ?? "태그 집계를 확인해 주세요."}</h2>
        <p>{catalog.data.message}</p>
        <button className="back-button" onClick={catalog.retry}>목록 다시 확인</button>
      </section>)}
    {invalidParameters && (profileParam || tagParam || params.has("runId") || appRaw) && <p role="alert">태그·집계 조건·실행 ID·비교 게임 주소를 확인해 주세요. <button onClick={() => setParams(new URLSearchParams(), { state: listNavigationState(routeState) })}>현재 게시 목록에서 다시 선택</button></p>}
    {canQueryView && <>
      <StatePanel loading={view.loading} />
      {view.error && <section className="trend-chart-panel" role="alert">
        <h2>태그 시장 통계를 불러오지 못했습니다.</h2>
        <p>{marketError(view.error)}</p>
        {view.error instanceof ApiError && view.error.code === "MARKET_BENCHMARK_NOT_FOUND"
          ? <button className="back-button" onClick={wholeRun}>이 고정 집계의 게임군 전체 보기</button>
          : <button className="back-button" onClick={changedContext(view.error) ? latest : view.retry}>{changedContext(view.error) ? "현재 게시 자료 다시 선택" : "자료 다시 확인"}</button>}
      </section>}
      {view.data && <MarketDetails view={view.data} />}
    </>}
    {!scopes.length && catalog.data?.state === "AVAILABLE" && <EmptyState message="게시된 집계 조건과 태그 데이터 없음. 자료가 준비되면 이곳에서 확인할 수 있습니다. 자료 없음은 CCU가 영이라는 뜻이 아닙니다." />}
  </Frame>;
}
