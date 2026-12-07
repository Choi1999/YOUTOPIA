import { EmptyState, number, StatePanel, time, useResource } from "./components";
import { reviewActivityApi, type ReviewActivityView, type ReviewCoverage } from "./reviewActivityApi";

const stateText: Record<string, string> = {
  NOT_CONFIGURED: "최근 리뷰 수 집계가 아직 연결되지 않았습니다.",
  PENDING_CONTRACT: "최근 리뷰 수 조회에 필요한 자료 구조가 준비되지 않았습니다.",
  PERMISSION_UNCONFIRMED: "최근 리뷰 수를 조회할 권한을 확인하지 못했습니다.",
  SOURCE_UNAVAILABLE: "최근 리뷰 수 원천을 조회하지 못했습니다.",
};
const signed = (value: number) => `${value > 0 ? "+" : ""}${number(value)}`;
const scope = (coverage: ReviewCoverage) => coverage === "COMPLETE_FOR_QUERY" ? "해당 조회 조건 수집 완료"
  : coverage === "PARTIAL" ? "부분 수집 · 확보된 리뷰만 집계" : "기간 수집 자료 없음";

function ActivityChart({ view }: { view: ReviewActivityView }) {
  const known = view.daily.filter(day => day.count !== null);
  if (!known.length) return <p className="chart-caption">선택 기간의 일별 작성 건수는 미제공입니다.</p>;
  const maximum = Math.max(1, ...known.map(day => day.count!));
  const width = 880, height = 150, left = 40, top = 24, step = width / view.daily.length;
  return <figure className="service-bar-plot">
    <figcaption>최근 {view.days}일 · 일별 작성 리뷰 수(KST)</figcaption>
    <svg viewBox="0 0 960 220" role="img" aria-label="게임별 일별 작성 리뷰 수 (KST)">
      <line x1={left} y1={top + height} x2={left + width} y2={top + height} stroke="var(--border-default)" />
      <text x={left - 8} y={top + 4} textAnchor="end">{number(maximum)}</text>
      <text x={left - 8} y={top + height + 4} textAnchor="end">0</text>
      {view.daily.map((day, index) => {
        const x = left + index * step + step * .16, bar = (day.count ?? 0) / maximum * height;
        return <g key={day.date}>
          <title>{day.date}: {day.count === null ? "미제공" : `${number(day.count)}개`} · {scope(day.coverage)} · {day.completeDay ? "하루 전체 시간" : "하루 일부 시간"}</title>
          {day.count === null ? <text x={x + step * .34} y={top + height - 8} textAnchor="middle">?</text>
            : <rect x={x} y={top + height - bar} width={step * .68} height={bar} rx="2" fill="var(--accent-primary, #6556e8)" opacity={day.coverage === "COMPLETE_FOR_QUERY" && day.completeDay ? 1 : .5} />}
          {(view.daily.length <= 8 || index % 5 === 0 || index === view.daily.length - 1)
            && <text x={x + step * .34} y={top + height + 23} textAnchor="middle">{day.date.slice(5).replace("-", "/")}</text>}
        </g>;
      })}
    </svg>
    <p className="chart-caption">?는 자료 없음이며 0개가 아닙니다. 옅은 막대는 부분 수집 또는 하루 일부 시간입니다.</p>
    <details><summary>일별 작성 건수 표</summary>
      <table className="service-table"><thead><tr><th>작성일(KST)</th><th>확보 리뷰 수</th><th>수집 범위</th></tr></thead>
        <tbody>{view.daily.map(day => <tr key={day.date}><td>{day.date}</td><td>{day.count === null ? "미제공" : `${number(day.count)}개`}</td><td>{scope(day.coverage)}{!day.completeDay && " · 하루 일부 시간"}</td></tr>)}</tbody>
      </table>
    </details>
  </figure>;
}

/** Publication counts are visible without a completed classification model or an AI answer. */
export function ReviewActivityPanel({ appId, days }: { appId: number; days: 7 | 30 }) {
  const validApp = Number.isSafeInteger(appId) && appId > 0 && appId <= 4294967295;
  const resource = useResource(`review-activity:${appId}:${days}`, signal => validApp
    ? reviewActivityApi.view(appId, days, signal) : Promise.resolve(null));
  if (!validApp) return null;
  const view = resource.data;
  return <section className="trend-chart-panel review-activity" aria-label="게임별 최근 리뷰 수">
    <h2>최근 리뷰 수</h2>
    <p className="chart-caption">한국어 리뷰의 최초 작성일 기준입니다. 모델 분석이 완료되지 않은 리뷰도 작성 수에 포함합니다.</p>
    <StatePanel loading={resource.loading} error={resource.error} retry={resource.retry} />
    {view && (stateText[view.state] ? <EmptyState title="최근 리뷰 수 미제공" message={stateText[view.state]}>
      <p>확인되지 않은 건수를 0개로 표시하지 않습니다.</p>
      <button className="back-button" onClick={resource.retry}>리뷰 수 다시 확인</button>
    </EmptyState> : <>
      <p className="chart-caption">조회 기준 {time(view.asOf)} · 최근 수집 {view.lastCollectedAt ? time(view.lastCollectedAt) : "미제공"}</p>
      {view.state === "NO_DATA" && <p role="status">선택 기간의 수집 자료가 없습니다. 과거 수집 자료를 최근 리뷰로 표시하지 않습니다.</p>}
      <div className="review-counts">
        {view.periods.map(period => <div key={period.days} role="group" aria-label={`최근 ${period.days}일 리뷰 수 지표`}>
          <span>최근 {period.days}일 작성 리뷰</span>
          <strong>{period.currentObserved === null ? "미제공" : `${number(period.currentObserved)}개`}</strong>
          <p>{scope(period.currentCoverage)}</p>
          {period.currentObserved === 0 && <p>{period.currentCoverage === "COMPLETE_FOR_QUERY" ? "조회 조건 안에서 확인된 0개입니다." : "확보된 표본에서 0개입니다. 전체 리뷰가 없다는 뜻은 아닙니다."}</p>}
          <p className="chart-caption">{time(period.currentWindow.from)} ~ {time(period.currentWindow.to)} 미만</p>
          <p>직전 {period.days}일: {period.previousObserved === null ? "미제공" : `${number(period.previousObserved)}개`} · {scope(period.previousCoverage)}</p>
          <p>증감: {period.changeCount === null ? "미제공" : `${signed(period.changeCount)}개`} · 증감률: {period.changePercent === null ? "미제공" : `${signed(period.changePercent)}%`}</p>
          {period.comparisonState === "ZERO_BASELINE" && <p className="chart-caption">직전 기간 0개로 증감률을 계산하지 않습니다.</p>}
          {period.comparisonState === "COVERAGE_INSUFFICIENT" && <p className="chart-caption">두 기간의 수집 완전성을 확인하지 못해 증가·감소를 판단하지 않습니다.</p>}
        </div>)}
      </div>
      <ActivityChart view={view} />
      <p className="chart-caption">이 게임의 지정한 언어·작성 기간에 대한 수집 지표입니다. 게임 전체 이용자 수나 전체 시장을 뜻하지 않습니다.</p>
      {view.limitations.length > 0 && <ul className="chart-caption">{view.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>}
    </>)}
  </section>;
}
