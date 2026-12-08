import { useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ApiError, errorText } from "./api";
import { EmptyState, Frame, number, StatePanel, time, useResource } from "./components";
import { useSession } from "./SessionProvider";
import { ReviewChangeSummary } from "./ReviewChangeSummary";
import "./ReviewAnswer.css";
import { listNavigationState, marketReturnHref, navigationState, reviewNavigationState } from "./insightNavigation";
import {
  reviewInsightsApi,
  uuid,
  type InsightAnswer,
  type InsightContextRequest,
  type InsightEvidence,
  type InsightMetric,
  type InsightPoint,
  type InsightPrepared,
  type InsightQuestion,
  type InsightRequest,
  type InsightSource,
  type ReviewInsightView,
} from "./reviewInsightsApi";

const fallbackQuestions = [
  { id: "SUMMARY" as const, text: "평가 흐름을 요약해 주세요" },
  { id: "CAUSES" as const, text: "원인 후보와 한계를 설명해 주세요" },
  { id: "IMPROVEMENTS" as const, text: "검토할 개선 방향을 제안해 주세요" },
  { id: "REVIEW_ACTIVITY" as const, text: "최근 리뷰 추이" },
];
const stateNames: Record<string, string> = {
  PARTIAL: "확인된 게임의 리뷰 분석 자료만 표시합니다.",
  NOT_CONFIGURED: "리뷰 분석 자료가 아직 연결되지 않았습니다.",
  PENDING_CONTRACT: "리뷰 분석 자료의 조회 연결을 준비하고 있습니다.",
  PERMISSION_UNCONFIRMED: "리뷰 분석 자료의 조회 권한을 확인하지 못했습니다.",
  NO_DATA: "선택한 기간의 공개 분석 자료가 없습니다.",
  NOT_ANALYZED: "수집한 리뷰의 모델 분석이 아직 완료되지 않았습니다.",
  SNAPSHOT_INVALID: "분석 자료의 무결성을 확인하지 못했습니다.",
  SOURCE_UNAVAILABLE: "분석 자료를 조회할 수 없습니다.",
};
const emptyStates = new Set(["NOT_CONFIGURED", "NO_DATA", "NOT_ANALYZED"]);
const sourceHelp: Record<string, string> = {
  PENDING_CONTRACT: "분석 자료의 연결이 준비되면 다시 확인할 수 있습니다. 리뷰 0건이나 평가 없음으로 판정한 상태는 아닙니다.",
  PERMISSION_UNCONFIRMED: "서비스의 자료 조회 권한을 확인해야 합니다. 운영자에게 문의하거나 권한 확인 후 다시 조회해 주세요.",
};
const contextError = (error: unknown) =>
  error instanceof ApiError &&
  error.code !== "CHAT_REQUEST_IN_PROGRESS" &&
  (["INSIGHT_CONTEXT_CHANGED", "INSIGHT_SNAPSHOT_EXPIRED", "INSIGHT_SNAPSHOT_NOT_FOUND"].includes(error.code) ||
    error.status === 409 || error.status === 404);

export function insightError(error: unknown) {
  if (contextError(error)) return "선택한 분석 묶음 또는 질문에 연결된 관측 자료가 변경됐습니다. 자료를 다시 준비해 주세요.";
  if (error instanceof ApiError && error.code === "INSIGHT_EVIDENCE_NOT_FOUND") return "질문에 맞는 원문을 찾지 못해 유료 답변을 요청하지 않았습니다.";
  if (error instanceof ApiError && error.code === "INSIGHT_DATA_NOT_READY") return "질문에 사용할 원문 자료가 아직 준비되지 않았습니다.";
  if (error instanceof ApiError && error.code === "INVALID_RESPONSE") return "서버 응답을 확인할 수 없습니다. 다른 게임·기간의 답변이나 검증되지 않은 자료는 표시하지 않습니다.";
  return errorText(error);
}

function sourceHref(value: string) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && ["steamcommunity.com", "store.steampowered.com"].includes(url.hostname)
      ? url.href : undefined;
  } catch {
    return undefined;
  }
}
const denominator = (metric: InsightMetric) =>
  metric.id.startsWith("steam.ccu.") ? "관측 지점 " + number(metric.denominator) + "개"
    : metric.id.startsWith("youtube.") ? "기준 시각까지 발견된 연결 영상 " + number(metric.denominator) + "개"
      : "수집 리뷰 " + number(metric.denominator) + "개";
const unit = (value: string) => value === "reviews" || value === "videos" ? "개" : value === "players" ? "명" : value;
const hasActivity = (view: ReviewInsightView) => Boolean(view.recentActivity && view.recentActivity.state !== "UNAVAILABLE");
const hasScopedEmptyActivity = (view: ReviewInsightView) =>
  view.state === "NO_DATA" && hasActivity(view) && Boolean(view.snapshotId && view.contextDigest && view.window);
const isActivityAnswer = (prepared?: InsightPrepared) => prepared?.retrievalMode === "OBSERVED_REVIEW_ACTIVITY_METRICS";
const signed = (value: number) => `${value > 0 ? "+" : ""}${number(value)}`;

function followReference(event: MouseEvent<HTMLAnchorElement>) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const href = event.currentTarget.getAttribute("href");
  const target = href?.startsWith("#") ? document.getElementById(href.slice(1)) : null;
  if (!target) return;
  event.preventDefault();
  for (let parent = target.parentElement; parent; parent = parent.parentElement) {
    if (parent.tagName === "DETAILS") (parent as HTMLDetailsElement).open = true;
  }
  target.focus({ preventScroll: true });
  target.scrollIntoView?.({ block: "start" });
}

export function RecentReviewActivity({ view }: { view: ReviewInsightView }) {
  const activity = view.recentActivity;
  if (!activity || activity.state === "UNAVAILABLE") {
    return <section className="trend-chart-panel" id="review-recent-activity" tabIndex={-1} aria-label="최근 리뷰 작성 현황">
      <h2>최근 리뷰 작성 현황</h2>
      <EmptyState message="작성일 기준 데이터 없음. 자료가 연결되면 최근 7일·30일 작성 리뷰 수와 일별 추이를 표시합니다.">
        <p>작성일별 집계 미제공</p>
        <p className="chart-caption">자료 미제공을 0개로 표시하지 않습니다.</p>
      </EmptyState>
    </section>;
  }
  const partial = activity.state === "PARTIAL";
  const daily = activity.daily;
  const maximum = Math.max(1, ...daily.map(day => day.count));
  const left = 40, top = 24, width = 880, height = 160;
  const step = width / Math.max(daily.length, 1);
  return <section className="trend-chart-panel" id="review-recent-activity" tabIndex={-1} aria-label="최근 리뷰 작성 현황">
    <h2>최근 리뷰 작성 현황</h2>
    <p>리뷰 작성일 기준 · 한국 시간(KST) · 기준일 {time(activity.asOf)}</p>
    <p className="chart-caption">{partial ? "일부 수집 자료 · 확보된 리뷰 범위의 작성 수입니다." : "해당 조회 조건 완전 수집 · 지정한 한국어 리뷰·작성 기간 범위입니다."} Steam 전체 리뷰나 게임 전체 이용자 수를 뜻하지 않습니다. 분석 실패·판정 보류 리뷰도 작성 수에 포함합니다.</p>
    <p className="chart-caption">확보 범위 {time(activity.availableWindow?.from)} ~ {time(activity.availableWindow?.to)} 미만</p>
    <div className="review-counts">
      {activity.periods.map(period => <div key={period.days} aria-label={`최근 ${period.days}일 작성 리뷰`}>
        <span>최근 {period.days}일 작성 리뷰</span>
        <strong>{period.currentCount === null ? "미제공" : `${number(period.currentCount)}개`}</strong>
        <span>{period.currentWindowCovered ? "기간 전체 포함" : "확보 범위만 포함 · 기간 일부"}</span>
        <span>{time(period.currentWindow.from)} ~ {time(period.currentWindow.to)} 미만</span>
        <span>직전 {period.days}일: {period.previousCount === null ? "미제공" : `${number(period.previousCount)}개`}</span>
        <span>증감: {period.changeCount === null ? "미제공" : `${signed(period.changeCount)}개`} · 증감률: {period.changePercent === null ? "미제공" : `${signed(period.changePercent)}%`}</span>
        {period.comparisonState === "ZERO_BASELINE" && <span>직전 기간 0개로 증감률을 계산하지 않습니다.</span>}
        {period.comparisonState === "PARTIAL_SOURCE" && <span>수집 범위 차이로 증가·감소를 판단하지 않습니다.</span>}
      </div>)}
    </div>
    <figure className="service-bar-plot">
      <figcaption>선택한 최근 {view.days}일 · 일별 작성 리뷰 수(KST)</figcaption>
      <svg viewBox="0 0 960 230" role="img" aria-label="일별 작성 리뷰 수 (KST)">
        <line x1={left} y1={top + height} x2={left + width} y2={top + height} stroke="var(--border-default)" />
        <text x={left - 10} y={top + 5} textAnchor="end">{number(maximum)}</text>
        <text x={left - 10} y={top + height + 4} textAnchor="end">0</text>
        {daily.map((day, index) => {
          const barHeight = day.count / maximum * height;
          const x = left + index * step + step * .16;
          return <g key={day.date}>
            <title>{day.date}: {number(day.count)}개 · {day.completeDay ? "24시간 포함" : "하루 일부 포함"}</title>
            <rect x={x} y={top + height - barHeight} width={step * .68} height={barHeight} rx="2" fill="var(--accent-primary, #6556e8)" opacity={day.completeDay ? 1 : .55} />
            {daily.length <= 8 && <text x={left + (index + .5) * step} y={top + height - barHeight - 6} textAnchor="middle">{number(day.count)}</text>}
            {(daily.length <= 8 || index % 5 === 0 || index === daily.length - 1) && <text x={left + (index + .5) * step} y={top + height + 23} textAnchor="middle">{day.date.slice(5).replace("-", "/")}</text>}
          </g>;
        })}
      </svg>
      <p className="chart-caption">일별 수집 시각이 아닌 원문 작성일로 집계합니다. 옅은 막대는 해당 날짜의 일부 시간만 포함합니다. 0개는 확보된 범위에서 확인된 작성 수이며, 24시간 포함도 Steam 전체 수집을 의미하지 않습니다.</p>
    </figure>
    {activity.limitations.length > 0 && <ul className="chart-caption">
      {activity.limitations.map((item, index) => <li key={index}>{item}</li>)}
    </ul>}
  </section>;
}

function Evidence({ items, prefix = "insight-evidence-", title = "기본 원문 발췌 · 참고 표본", modelLabels = true }: {
  items: InsightEvidence[];
  prefix?: string;
  title?: string;
  modelLabels?: boolean;
}) {
  return <section className="review-evidence" aria-label={title}>
    <h3>{title}</h3>
    <p className="chart-caption">실제 원문의 일부입니다. 모델이 검증한 근거 구간이나 게임 전체 이용자의 의견을 뜻하지 않습니다.</p>
    {items.length === 0 ? <EmptyState title="원문 발췌 데이터 없음" message="표시할 원문 발췌가 없습니다." /> : <ol>
      {items.map(evidence => <li key={evidence.id} id={prefix + encodeURIComponent(evidence.id)} tabIndex={-1}>
        <blockquote>{evidence.quote}</blockquote>
        <p className="chart-caption">작성 {time(evidence.createdAt)}{modelLabels && <> · 실험 모델 예측 후보: {evidence.labels.join(", ") || "빈 예측"}</>}</p>
        {sourceHref(evidence.sourceUrl)
          ? <a href={sourceHref(evidence.sourceUrl)} target="_blank" rel="noopener noreferrer">Steam 리뷰 페이지</a>
          : <p>원문 링크 미제공</p>}
      </li>)}
    </ol>}
  </section>;
}

function SourceFacts({ sources, metrics, prefix }: { sources: InsightSource[]; metrics: InsightMetric[]; prefix: string }) {
  return <section className="review-source-facts" aria-label="질문에 연결된 관측 자료">
    <h4>이 질문에 연결된 관측 자료</h4>
    <p className="chart-caption">기록된 리뷰 메타데이터·처리 건수와 기간 내 실제 관측입니다. 모델의 항목별 감성 예측은 이 사실 목록에 넣지 않습니다.</p>
    {sources.map(source => <article className="review-source-card" key={source.source} aria-label={source.source + " 원천 상태"}>
      <h5>{source.source} · {source.state}</h5>
      <p>{source.note}</p>
      <p className="chart-caption">범위 {time(source.from)} ~ {time(source.to)} 미만 · {source.source === "STEAM_REVIEW_PUBLICATION" ? "실제 수집 시각 미제공" : `관측 ${time(source.observedAt)}`}</p>
      <p className="chart-caption">모집단: {source.population}</p>
      {source.metricIds.length > 0 ? <dl>
        {source.metricIds.map(id => {
          const metric = metrics.find(metric => metric.id === id)!;
          const firstSource = sources.find(item => item.metricIds.includes(id)) === source;
          return <div key={id} id={firstSource ? prefix + "metric-" + encodeURIComponent(id) : undefined} tabIndex={firstSource ? -1 : undefined}>
            <dt>{metric.label}</dt>
            <dd>{number(metric.value)}{unit(metric.unit)} · 기준 {denominator(metric)}</dd>
          </div>;
        })}
      </dl> : <p>제공되는 관측 수치가 없습니다. 자료 미지원·누락을 영으로 표시하지 않습니다.</p>}
    </article>)}
  </section>;
}

function Points({ title, items, answer, prefix }: {
  title: string;
  items: InsightPoint[];
  answer: InsightAnswer;
  prefix: string;
}) {
  return !items.length ? null : <section className="review-answer-section">
    <h4>{title}</h4>
    <ul>{items.map((point, index) => <li key={index}>
      <p>{point.text}</p>
      {point.metricIds.map(id => {
        const metric = answer.metrics.find(metric => metric.id === id)!;
        return <a className="review-reference" key={id} href={"#" + prefix + "metric-" + encodeURIComponent(id)} onClick={followReference}>{metric.label}: {number(metric.value)}{unit(metric.unit)} · 기준 {denominator(metric)}</a>;
      })}
      {point.evidenceIds.map(id => <a className="review-reference" key={id} href={"#" + prefix + encodeURIComponent(id)} onClick={followReference}>이 질문의 원문 {id}</a>)}
    </li>)}</ul>
  </section>;
}

const uniqueText = (items: string[]) => [...new Set(items.map(item => item.trim()).filter(Boolean))];

function ReviewAnswer({ answer, prefix, scopeLabel }: { answer: InsightAnswer; prefix: string; scopeLabel: string }) {
  const region = useRef<HTMLElement>(null);
  const focused = useRef(false);
  const limitations = uniqueText(answer.limitations);
  useLayoutEffect(() => {
    if (!region.current || focused.current) return;
    focused.current = true;
    region.current.focus({ preventScroll: true });
    region.current.scrollIntoView?.({ block: "start" });
  }, []);
  return <section ref={region} id={prefix + "answer"} className="review-answer" aria-label="리뷰 답변" tabIndex={-1}>
    <p className="chart-caption">질문 대상: {scopeLabel}</p>
    <p className="review-answer-ready" role="status">답변이 준비됐습니다.</p>
    <p className="review-answer-summary">{answer.summary}</p>
    {answer.replayed && <p className="chart-caption">같은 요청에 저장된 답변입니다.</p>}
    <Points title="관측 결과" items={answer.observations} answer={answer} prefix={prefix} />
    <Points title="해석" items={answer.interpretations} answer={answer} prefix={prefix} />
    <Points title="원인 후보 · 미확정 가설" items={answer.causeCandidates} answer={answer} prefix={prefix} />
    <Points title="개선 방향 · 검토 제안" items={answer.recommendations} answer={answer} prefix={prefix} />
    {limitations.length > 0 && <details className="review-answer-limits">
      <summary>답변의 한계</summary>
      <ul>{limitations.map(limit => <li key={limit}>{limit}</li>)}</ul>
    </details>}
  </section>;
}

type Turn = {
  id: string;
  input: InsightContextRequest;
  request?: InsightRequest;
  prepared?: InsightPrepared;
  state: "preparing" | "prepared" | "no_match" | "pending" | "complete" | "error" | "unknown";
  question: string;
  answer?: InsightAnswer;
  message?: string;
  contextChanged?: boolean;
};

function InsightChat({ view }: { view: ReviewInsightView }) {
  const location = useLocation();
  const session = useSession();
  const admin = session.status === "authenticated" && session.identity?.kind === "ADMIN";
  const scopeLabel = `${view.gameName || `Steam ${view.appId}`} · 최근 ${view.days}일`;
  // Source-only reviews and a verified observed-zero count remain useful even
  // when the classifier or paid provider is not available.
  const rawAvailable = ["READY", "NOT_ANALYZED"].includes(view.state) && view.counts.collected > 0;
  const canPrepare = admin && (rawAvailable || hasScopedEmptyActivity(view)) && Boolean(view.snapshotId && view.contextDigest);
  const status = useResource("review-chat-status:" + canPrepare,
    signal => canPrepare ? reviewInsightsApi.status(signal) : Promise.resolve(null));
  const [turns, setTurns] = useState<Turn[]>([]);
  const [custom, setCustom] = useState("");
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const epoch = useRef(0);
  const inFlight = useRef(false);
  const paidReady = useRef(false);
  const activityReady = useRef(false);
  paidReady.current = Boolean(status.data?.available);
  activityReady.current = Boolean(status.data?.activityAvailable);
  useLayoutEffect(() => () => {
    ++epoch.current;
    pending.current?.abort();
  }, []);

  async function ask(questionId: InsightQuestion, question: string, prior?: Turn) {
    const text = custom.trim();
    if (!canPrepare || (!rawAvailable && questionId !== "REVIEW_ACTIVITY") || inFlight.current ||
      (!prior && blocked) || !view.snapshotId || !view.contextDigest ||
      (questionId === "CUSTOM" && !prior && (!text || Array.from(text).length > 400))) return;
    const version = epoch.current;
    const cancel = new AbortController();
    pending.current = cancel;
    inFlight.current = true;
    setBusy(true);
    const input = prior?.input ?? {
      appId: view.appId,
      days: view.days,
      snapshotId: view.snapshotId,
      contextDigest: view.contextDigest,
      questionId,
      ...(questionId === "CUSTOM" ? { text } : {}),
    };
    let turn: Turn = {
      id: prior?.id ?? crypto.randomUUID(),
      input,
      question,
      state: prior?.prepared ? "prepared" : "preparing",
      prepared: prior?.prepared,
      request: prior?.request,
    };
    setTurns(old => prior ? old.map(item => item.id === turn.id ? turn : item) : [turn]);
    const isCurrent = () => version === epoch.current && !cancel.signal.aborted;
    const publish = (result: Turn) => {
      if (isCurrent()) setTurns(old => old.map(item => item.id === turn.id ? result : item));
    };
    let answerStarted = false;
    let paidStarted = false;
    try {
      const prepared = prior?.prepared ?? await reviewInsightsApi.context(input, view, session.identity!.id, cancel.signal);
      if (!isCurrent()) return;
      turn = { ...turn, prepared, question: prepared.questionText };
      if (!prepared.answerable) {
        publish({ ...turn, state: "no_match", message:
          (questionId === "REVIEW_ACTIVITY" ? "작성일 기준 관측 자료를 준비하지 못했습니다." : "질문과 일치하는 원문을 찾지 못했습니다.") +
          " 유료 API 호출과 호출 예산 차감은 하지 않았습니다. 질문 또는 자료 범위를 확인해 주세요." });
        return;
      }
      const activityAnswer = isActivityAnswer(prepared);
      if (!prior) {
        publish({ ...turn, state: "prepared", message: activityAnswer
          ? "작성 수 자료 준비 완료 · 답변은 아직 요청하지 않았습니다. 준비된 관측 자료로 답변을 확인할 수 있습니다."
          : "무료 자료 준비를 마쳤습니다. 유료 답변은 아직 요청하지 않았습니다." });
        return;
      }
      if (!(activityAnswer ? activityReady.current : paidReady.current)) {
        publish({ ...turn, state: prior?.state === "unknown" ? "unknown" : "prepared", message: activityAnswer
          ? "작성 수의 관측 자료를 준비했습니다. 현재 작성 수 답변 기능을 사용할 수 없습니다. 기능 상태를 확인한 뒤 요청해 주세요."
          : "무료 자료 준비를 마쳤습니다. 현재 유료 답변을 요청할 수 없습니다. 호출 상태를 확인한 뒤 준비된 자료로 직접 요청할 수 있습니다." });
        return;
      }
      // Manual receipt reconciliation preserves both digests and the original UUID.
      const request = prior?.request ?? { ...input, requestId: turn.id, answerContextDigest: prepared.answerContextDigest };
      turn = { ...turn, request, state: "pending" };
      publish(turn);
      answerStarted = true;
      paidStarted = !activityAnswer;
      const answer = await reviewInsightsApi.answer(request, prepared, session.identity!.id, cancel.signal);
      publish({ ...turn, state: "complete", answer });
      if (isCurrent()) setBlocked(false);
    } catch (error) {
      if (!isCurrent()) return;
      const unknown = answerStarted && error instanceof ApiError && (error.status === 0 || error.code === "CHAT_REQUEST_IN_PROGRESS");
      const changed = contextError(error);
      publish({ ...turn, state: unknown ? "unknown" : "error", contextChanged: changed, message: insightError(error) +
        (unknown ? " 처리 결과 미확인: 자동 재전송하지 않습니다."
          : !answerStarted ? " 답변 요청은 시작하지 않았습니다."
            : !paidStarted ? " 외부 API는 호출하지 않는 작성 수 답변입니다." : "") });
      setBlocked(unknown || changed);
    } finally {
      if (isCurrent()) {
        inFlight.current = false;
        setBusy(false);
      }
    }
  }

  return <section className="trend-chart-panel review-chat" aria-labelledby="review-chat-title">
    <h2 id="review-chat-title">리뷰 인사이트 도우미</h2>
    <p className="review-chat-scope" aria-label="현재 질문 대상"><strong>{scopeLabel}</strong></p>
    <p>질문마다 같은 게임·기간의 원문을 다시 고르고 기록된 관측 자료를 연결합니다. 원인 후보는 확인된 인과관계가 아닙니다.</p>
    <p className="chart-caption">먼저 무료로 자료를 준비합니다. 작성 수는 기록된 관측 자료로 설명하며 외부 API를 호출하지 않습니다. 원문 해석은 준비된 근거를 확인한 뒤 유료 답변 버튼을 눌러 요청합니다. 모델이 항목을 예측하지 못한 원문도 검색하며 대화 이력은 전송하지 않습니다.</p>
    {!admin ? <p role="status">질문은 관리자 시연 계정에서 이용할 수 있습니다. <Link to="/admin/login" state={{ from: location.pathname + location.search, loginReturnState: navigationState(location.state) }}>관리자 로그인</Link></p> : <>
      <p role="status">{status.loading ? "유료 호출 가능 상태 확인 중 · 무료 자료 준비는 이용할 수 있습니다." : status.error ? insightError(status.error) : status.data?.message ?? "유료 호출 상태 미확인"}</p>
      {(!status.data?.available || status.error) && <button className="back-button" disabled={status.loading || busy} onClick={status.retry}>호출 상태 다시 확인</button>}
    </>}
    <div className="chat-fixed-questions" role="group" aria-label="리뷰 분석 질문">
      {(status.data?.questions ?? fallbackQuestions).map(question => <button key={question.id} disabled={!canPrepare || !rawAvailable && question.id !== "REVIEW_ACTIVITY" || busy || blocked} onClick={() => { void ask(question.id, question.text); }}>{question.text}</button>)}
    </div>
    <form onSubmit={event => { event.preventDefault(); void ask("CUSTOM", custom.trim()); }}>
      <label htmlFor="review-custom-question">선택한 리뷰 자료에 질문하기</label>
      <textarea id="review-custom-question" value={custom} onChange={event => { setCustom(event.target.value); setTurns([]); }} rows={3} maxLength={800} disabled={!canPrepare || !rawAvailable || busy || blocked} placeholder="예: 로딩에 관한 원문과 관측 자료로 어떤 점을 확인할 수 있나요?" />
      <div className="review-question-footer">
        <small>{Array.from(custom).length}/400자 · 자료 준비는 무료입니다.</small>
        <button className="primary-action" disabled={!canPrepare || !rawAvailable || busy || blocked || !custom.trim() || Array.from(custom.trim()).length > 400}>질문 자료 무료 준비</button>
      </div>
    </form>
    <div className="review-turns" aria-live="polite" aria-busy={busy}>
      {turns.map(turn => {
        const prefix = "insight-turn-" + turn.id + "-";
        return <article key={turn.id}>
          <h3>{turn.question}</h3>
          {turn.answer && <ReviewAnswer answer={turn.answer} prefix={prefix} scopeLabel={scopeLabel} />}
          {turn.state === "preparing" && <p role="status">질문별 원문과 관측 자료를 무료로 준비하고 있습니다.</p>}
          {turn.state === "pending" && <p role="status">준비된 원문과 관측 자료로 답변을 기다리고 있습니다.</p>}
          {turn.message && (turn.state === "no_match"
            ? <EmptyState title="질문 근거 데이터 없음" message={turn.message} />
            : <p role={turn.state === "prepared" ? "status" : "alert"}>{turn.message}</p>)}
          {turn.state === "unknown" && <>
            <p className="chart-caption">{isActivityAnswer(turn.prepared) ? "같은 요청 ID와 준비한 관측 자료로 작성 수 답변을 다시 확인합니다. 외부 API는 호출하지 않습니다." : "같은 요청 ID와 준비한 자료로 저장된 응답을 확인합니다. 최초 요청이 서버에 접수되지 않았다면 유료 API 호출이 시작되고 호출 한도가 차감될 수 있습니다."}</p>
            <button disabled={busy || !canPrepare || !(isActivityAnswer(turn.prepared) ? status.data?.activityAvailable : status.data?.available)} onClick={() => { void ask(turn.input.questionId, turn.question, turn); }}>동일 요청으로 다시 확인</button>
          </>}
          {turn.state === "prepared" && <button disabled={busy || !canPrepare || !(isActivityAnswer(turn.prepared) ? status.data?.activityAvailable : status.data?.available)} onClick={() => { void ask(turn.input.questionId, turn.question, turn); }}>{isActivityAnswer(turn.prepared) ? "준비된 관측 자료로 답변 보기" : "준비된 자료로 유료 답변 요청"}</button>}
          {turn.contextChanged && <button disabled={busy} onClick={() => setBlocked(false)}>질문을 다시 선택해 자료 새로 준비</button>}
          {turn.prepared && <p className="chart-caption" aria-label="질문 자료 요약">선택 원문 {turn.prepared.evidence.length}건 · 연결된 관측 지표 {turn.prepared.metrics.length}개. 필요한 근거는 아래에서 펼쳐 볼 수 있습니다.</p>}
          {turn.prepared && <details key={turn.id + (turn.answer ? "-complete" : "-prepared")} className="review-question-sources">
            <summary>이 질문에 선택된 원문과 관측 자료</summary>
            <p className="chart-caption">{turn.prepared.retrievalMode === "OBSERVED_REVIEW_ACTIVITY_METRICS" ? "작성일 기준 관측 수와 수집 범위로 설명합니다. 원문 내용·평가 원인을 추정하지 않습니다." : "질문에 맞는 단어·제한된 동의어 또는 기록된 메타데이터로 고른 자료입니다. 전체 의견을 대표하는 표본은 아닙니다."}</p>
            <details className="review-search-details">
              <summary>검색 정보</summary>
              <p className="chart-caption">검색 방식: {turn.prepared.retrievalMode} · 정책: {turn.prepared.retrievalPolicy}</p>
            </details>
            <SourceFacts sources={turn.prepared.sources} metrics={turn.prepared.metrics} prefix={prefix} />
            {turn.prepared.evidence.length > 0 || turn.prepared.retrievalMode !== "OBSERVED_REVIEW_ACTIVITY_METRICS"
              ? <Evidence items={turn.prepared.evidence} prefix={prefix} title="이 질문에 사용한 원문" modelLabels={false} /> : null}
            {turn.prepared.limitations.length > 0 && <ul className="chart-caption">
              {uniqueText(turn.prepared.limitations).map(limit => <li key={limit}>{limit}</li>)}
            </ul>}
          </details>}
        </article>;
      })}
    </div>
    <p className="chart-caption">게임·기간·분석 묶음 또는 로그인 상태를 바꾸면 이전 대화를 숨기고 새 문맥으로 시작합니다. 실패한 요청은 자동 재시도하지 않습니다.</p>
  </section>;
}

function AspectPredictions({ view }: { view: ReviewInsightView }) {
  const [requestedScope, setRequestedScope] = useState<"parent" | "leaf">("parent");
  const hasParents = view.parentAspects !== undefined;
  const scope = hasParents ? requestedScope : "leaf";
  const hasRows = scope === "parent" ? Boolean(view.parentAspects?.length) : view.aspects.length > 0;
  return <section className="trend-chart-panel review-model-candidates">
    <h2>실험 모델의 항목 예측 후보</h2>
    <p>아래 수치는 모델의 검수되지 않은 출력입니다. 실제 이용자 의견 분포나 정확도·긍정 비율을 뜻하지 않으며, 답변의 관측 사실 근거로 전달하지 않습니다.</p>
    <p className="chart-caption">모델 분석 완료 {number(view.counts.analyzed)}개 고유 리뷰 기준입니다. 여러 항목을 평가한 리뷰는 각 항목에 포함됩니다.</p>
    <label className="game-filters">평가 집계 수준
      <select value={scope} onChange={event => setRequestedScope(event.target.value === "leaf" ? "leaf" : "parent")}>
        <option value="parent" disabled={!hasParents}>상위 분야{hasParents ? "" : " · 집계 미제공"}</option>
        <option value="leaf">세부 항목</option>
      </select>
    </label>
    {!hasParents && <p className="chart-caption" role="status">상위 집계 미제공 · 현재 자료에는 세부 항목 집계만 있어 이를 표시합니다. 세부 건수를 더해 상위 분야 건수로 대체하지 않습니다.</p>}
    {scope === "parent" && <p className="chart-caption">같은 리뷰의 세부 예측을 상위 분야별로 한 번씩 묶은 서버 집계입니다. 같은 분야의 다른 세부 항목에서 긍정·부정이 함께 나오면 양면으로 표시합니다.</p>}
    {hasRows ? <div className="review-table-scroll" tabIndex={0} role="region" aria-label="리뷰 항목별 집계 가로 스크롤">
      <table>
        <caption className="sr-only">{scope === "parent" ? "상위 분야" : "세부 항목"}의 긍정·부정·양면 예측</caption>
        <thead><tr><th>{scope === "parent" ? "상위 분야" : "분류 / 평가 항목"}</th><th>긍정만</th><th>부정만</th><th>양면</th><th>{scope === "parent" ? "해당 분야 고유 리뷰" : "해당 항목 고유 리뷰"}</th></tr></thead>
        <tbody>{scope === "parent" ? view.parentAspects!.map(aspect => <tr key={aspect.parentId}>
          <th scope="row">{aspect.label}</th>
          <td>{number(aspect.positiveOnly)}</td><td>{number(aspect.negativeOnly)}</td><td>{number(aspect.mixed)}</td><td>{number(aspect.uniqueReviews)}</td>
        </tr>) : view.aspects.map(aspect => <tr key={aspect.leafId}>
          <th scope="row"><small>{aspect.category}</small>{" "}{aspect.label}</th>
          <td>{number(aspect.positiveOnly)}</td><td>{number(aspect.negativeOnly)}</td><td>{number(aspect.mixed)}</td><td>{number(aspect.uniqueReviews)}</td>
        </tr>)}</tbody>
      </table>
    </div> : <EmptyState title={scope === "parent" ? "상위 분야 예측 데이터 없음" : "항목 예측 데이터 없음"} message={`표시할 ${scope === "parent" ? "상위 분야" : "세부 항목"} 예측이 없습니다. 원문 작성 건수와 모델의 항목 예측 결과는 구분합니다.`} />}
  </section>;
}

function InsightDetails({ view }: { view: ReviewInsightView }) {
  const session = useSession();
  const ownerKey = session.status + ":" + (session.identity?.id ?? "") + ":" + (session.identity?.authVersion ?? "") + ":" +
    (session.identity?.adminGeneration ?? "") + ":" + session.generation;
  const quality = view.state === "NOT_ANALYZED" ? "모델 분석 미완료"
    : view.qualityStatus === "EXPERIMENTAL" ? "실험 모델 예측 · 품질 검토 중" : view.qualityStatus || "모델 상태 미제공";
  return <>
    <section className="review-selected-scope">
      <div className="section-heading-row">
        <div>
          <h2>{view.gameName} · 최근 {view.days}일 리뷰 분석</h2>
          <p className="chart-caption">원문 작성 기간 {time(view.window?.from)} ~ {time(view.window?.to)} 미만</p>
        </div>
        <span className="review-quality-label">{quality}</span>
      </div>
    </section>
    <ReviewChangeSummary view={view} onReference={followReference} />
    <InsightChat key={ownerKey + ":" + view.appId + ":" + view.days + ":" + view.snapshotId + ":" + view.contextDigest} view={view} />
    <details className="review-analysis-details">
      <summary>분석 자료 자세히</summary>
      <section className="trend-chart-panel" aria-label="리뷰 분석 처리 현황">
        <h3>리뷰 분석 처리 현황</h3>
        <div className="review-counts">
          {[["기간 내 수집 리뷰", view.counts.collected], ["분석 완료", view.counts.analyzed], ["항목 예측 리뷰", view.counts.labeled], ["빈 예측", view.counts.noAspectPredicted], ["분석 실패", view.counts.failed], ["판정 보류", view.counts.abstained]].map(([label, count]) => <div key={label}>
            <span>{label}</span><strong>{number(count as number)}</strong>
          </div>)}
        </div>
        <p className="chart-caption">빈 예측은 사람이 확인한 ‘평가 없음’이 아닙니다. 같은 리뷰에서 같은 항목의 긍정·부정이 모두 예측되면 양면으로 집계합니다. 실패·보류는 분석 완료 분모에 포함하지 않습니다.</p>
        <details className="review-version">
          <summary>분석 자료와 모델 버전</summary>
          <dl>
            <dt>분석 묶음</dt><dd>{view.snapshotId}</dd>
            <dt>모델 버전</dt><dd>{view.modelVersion}</dd>
            <dt>분류 기준</dt><dd>{view.taxonomyVersion}</dd>
            <dt>원문 언어</dt><dd>{view.language}</dd>
            <dt>분석 자료 생성</dt><dd>{time(view.asOf)}</dd>
          </dl>
        </details>
      </section>
      <RecentReviewActivity view={view} />
      <AspectPredictions view={view} />
      <section className="review-limitations trend-chart-panel">
        <details>
          <summary>해석할 때 확인할 점</summary>
          <ul>{uniqueText([
            ...view.limitations,
            "난도 평가는 이용자층·숙련도·선호가 다른 체감 의견입니다. 플레이타임만으로 숙련도를 추정하거나 게임 간 절대 난도로 비교하지 않습니다.",
            "이 자료는 수집한 한국어 리뷰의 일부이며 게임 전체 이용자 비율·매출·인과관계를 확정하지 않습니다.",
          ]).map(limit => <li key={limit}>{limit}</li>)}</ul>
        </details>
      </section>
      <section className="trend-chart-panel" id="review-source-excerpts" tabIndex={-1}>
        <p className="chart-caption">아래는 기본 참고 표본입니다. 질문에 사용하는 원문은 모델 예측 성공 여부와 관계없이 별도로 검색해 답변 옆에 표시합니다.</p>
        <Evidence items={view.evidence} />
      </section>
    </details>
  </>;
}

export function ReviewInsightsPage() {
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const appParam = params.get("appId") ?? "";
  const appId = /^[1-9][0-9]{0,9}$/.test(appParam) && Number(appParam) <= 4294967295 ? Number(appParam) : null;
  const daysParam = params.get("days");
  const invalidDays = params.getAll("days").length > 1 || daysParam !== null && daysParam !== "7" && daysParam !== "30";
  const days = daysParam === "7" ? 7 : 30;
  const routeState = navigationState(location.state);
  const marketReturn = marketReturnHref(routeState, appId);
  const genre = params.get("genre") ?? "ALL";
  const snapshot = params.get("snapshotId") ?? undefined;
  const invalidSnapshot = params.getAll("snapshotId").length > 1 || snapshot !== undefined && !uuid(snapshot);
  const observationState = appId ? reviewNavigationState(routeState, appId, snapshot) : routeState;
  const games = useResource("review-insight-games", signal => reviewInsightsApi.games(signal));
  // Do not query details while a missing/unconfigured catalog is still loading.
  // An explicit archived snapshot or a source-only NOT_ANALYZED scope can still
  // be inspected even when it is absent from the currently analyzed game list.
  const catalogReady = Boolean(games.data && ["READY", "PARTIAL", "NOT_ANALYZED"].includes(games.data.state));
  const canQueryView = Boolean(appId && !invalidDays && !invalidSnapshot && games.data && (catalogReady || snapshot && games.data.state === "NO_DATA"));
  const view = useResource("review-view:" + canQueryView + ":" + appId + ":" + days + ":" + (snapshot ?? "") + ":" + invalidSnapshot,
    signal => canQueryView ? reviewInsightsApi.view(appId!, days, snapshot, signal) : Promise.resolve(null));
  const options = (games.data?.games ?? []).filter(game =>
    genre === "ALL" || genre === "UNKNOWN" && !game.genres.length || game.genres.some(genreOption => genreOption.id === genre));

  function change(key: string, value: string) {
    const nextParams = new URLSearchParams(params);
    nextParams.set(key, value);
    if (key === "appId" || key === "genre") nextParams.delete("snapshotId");
    if (key === "genre") nextParams.delete("appId");
    setParams(nextParams, { state: key === "appId" || key === "genre" ? listNavigationState(routeState) : routeState });
  }
  function latest() {
    const nextParams = new URLSearchParams(params);
    nextParams.delete("snapshotId");
    setParams(nextParams, { state: appId ? reviewNavigationState(routeState, appId) : listNavigationState(routeState) });
    if (!snapshot) view.retry();
  }

  return <Frame title="리뷰 인사이트">
    <p className="chart-caption">공개된 실제 분석 자료가 있는 게임만 목록에 표시합니다. Steam 순위·태그·영상 관측과 별도의 리뷰 분석 자료입니다.</p>
    <nav className="game-pagination" aria-label="관련 게임 자료">
      <Link to={routeState.returnTo ?? "/games"} state={listNavigationState(routeState)}>게임 목록으로</Link>
      {appId && !invalidDays && <>
        <Link to={"/games/steam:" + appId + "?days=" + days} state={observationState}>이 게임 관측 정보</Link>
        <Link to={"/games/steam:" + appId + "/steam?days=" + days} state={observationState}>Steam 관측</Link>
        <Link to={"/games/steam:" + appId + "/youtube?days=" + days} state={observationState}>YouTube 관측</Link>
      </>}
      <Link to={marketReturn ?? "/market-insights"} state={routeState}>{marketReturn ? "이전 태그 집계로 돌아가기" : "태그별 CCU 집계 살펴보기"}</Link>
    </nav>
    {marketReturn && <p className="chart-caption">태그 CCU 집계와 리뷰는 별도의 자료입니다. 각 화면의 기간과 관측 기준 시각을 확인해 주세요.</p>}
    <section className="review-answer-workspace" aria-label="리뷰 인사이트 작업 영역">
    <h2>게임과 기간을 선택해 질문하세요.</h2>
    <form className="game-filters review-insight-filters" onSubmit={event => event.preventDefault()}>
      <label>공식 장르
        <select value={genre} onChange={event => change("genre", event.target.value)} disabled={games.loading || !games.data?.games.length}>
          <option value="ALL">전체 공식 장르</option>
          <option value="UNKNOWN">공식 장르 정보 없음</option>
          {genre !== "ALL" && genre !== "UNKNOWN" && !games.data?.genres.some(gameGenre => gameGenre.id === genre) && <option value={genre}>현재 목록에 없는 장르</option>}
          {games.data?.genres.map(gameGenre => <option value={gameGenre.id} key={gameGenre.id}>{gameGenre.name}</option>)}
        </select>
      </label>
      <label>리뷰 분석 게임
        <select value={appId ?? ""} onChange={event => change("appId", event.target.value)} disabled={games.loading || !games.data?.games.length}>
          <option value="">게임을 선택해 주세요</option>
          {appId && !options.some(game => game.appId === appId) && <option value={appId}>Steam {appId} · 현재 공개 목록에 없음</option>}
          {options.map(game => <option key={game.appId} value={game.appId}>{game.name}</option>)}
        </select>
      </label>
      <label>리뷰 분석 기간
        <select value={invalidDays ? "" : days} onChange={event => change("days", event.target.value)}>
          {invalidDays && <option value="">7일 또는 30일 선택</option>}
          <option value="7">최근 7일</option><option value="30">최근 30일</option>
        </select>
      </label>
    </form>
    <p className="chart-caption">공식 장르는 Steam 태그나 순위 수집 분류와 다릅니다. 정보가 없는 게임은 ‘공식 장르 정보 없음’으로 구분합니다.</p>
    <StatePanel loading={games.loading} error={games.error} retry={games.retry} />
    {games.data && games.data.state !== "READY" && (emptyStates.has(games.data.state)
      ? <EmptyState title={stateNames[games.data.state]} message={games.data.state === "NOT_ANALYZED" ? "분석 결과 데이터 없음. 수집 원문과 모델 분석 결과는 구분합니다." : "리뷰 분석 데이터 없음. 자료가 준비되면 현재 화면에서 다시 확인할 수 있습니다."}>
        <p>{games.data.message}</p>
        <button className="back-button" onClick={games.retry}>목록 다시 확인</button>
      </EmptyState>
      : <section className="trend-chart-panel" role={["PARTIAL", "PENDING_CONTRACT"].includes(games.data.state) ? "status" : "alert"}>
        <h2>{stateNames[games.data.state] ?? "리뷰 분석 자료를 확인해 주세요."}</h2>
        <p>{games.data.message}</p>
        {sourceHelp[games.data.state] && <p>{sourceHelp[games.data.state]}</p>}
        <button className="back-button" onClick={games.retry}>목록 다시 확인</button>
      </section>)}
    {games.data?.games.length === 0 && games.data.state === "READY" && !appId && <EmptyState message="공개된 리뷰 분석 게임이 없습니다. 관측 목록의 게임이 모두 분석됐다는 뜻은 아닙니다.">
      <button className="back-button" onClick={games.retry}>목록 다시 확인</button>
    </EmptyState>}
    {appParam && !appId && <p role="alert">유효한 Steam 앱 ID를 선택해 주세요.</p>}
    {invalidDays && <p role="alert">리뷰 분석은 7일 또는 30일을 지원합니다. 기간을 선택하면 해당 범위를 조회합니다.</p>}
    {invalidSnapshot && <p role="alert">분석 묶음 주소가 올바르지 않습니다. <button onClick={latest}>최신 분석 자료 보기</button></p>}
    {canQueryView && <>
      <StatePanel loading={view.loading} />
      {view.error && <section className="trend-chart-panel" role="alert">
        <h2>리뷰 분석 자료를 불러오지 못했습니다.</h2>
        <p>{insightError(view.error)}</p>
        <button className="back-button" onClick={contextError(view.error) ? latest : view.retry}>{contextError(view.error) ? "최신 분석 자료 보기" : "자료 다시 확인"}</button>
      </section>}
      {view.data && (view.data.state === "READY" || view.data.state === "NOT_ANALYZED" || hasScopedEmptyActivity(view.data)) ? <>
        {view.data.state === "NOT_ANALYZED" && <EmptyState title={stateNames.NOT_ANALYZED} message="모델 분석 결과 데이터 없음. 모델 항목 분석을 완료했다고 표시하지 않습니다.">
          <p>확보된 원문과 메타데이터로 질문 자료를 준비할 수 있습니다.</p>
        </EmptyState>}
        <InsightDetails view={view.data} />
      </> : view.data && (emptyStates.has(view.data.state)
        ? <EmptyState title={stateNames[view.data.state]} message="선택한 게임·기간의 리뷰 분석 데이터 없음. 다른 기간을 선택하거나 자료를 다시 확인해 주세요.">
          <p>{view.data.message}</p>
          {snapshot && <button className="back-button" onClick={latest}>최신 분석 자료 보기</button>}
        </EmptyState>
        : <section className="trend-chart-panel" role={view.data.state === "PENDING_CONTRACT" ? "status" : "alert"}>
          <h2>{stateNames[view.data.state] ?? "리뷰 분석 상태 미확인"}</h2>
          <p>{view.data.message}</p>
          {sourceHelp[view.data.state] && <p>{sourceHelp[view.data.state]}</p>}
          <button className="back-button" onClick={latest}>자료 다시 확인</button>
        </section>)}
    </>}
    {!appId && games.data?.games.length !== 0 && !games.loading && <section className="trend-chart-panel">
      <h2>게임을 선택해 리뷰 분석을 확인하세요.</h2>
      <p>게임·기간을 고정한 집계와 원문 발췌를 확인하고, 그 자료에 관한 질문을 할 수 있습니다.</p>
    </section>}
    </section>
  </Frame>;
}
