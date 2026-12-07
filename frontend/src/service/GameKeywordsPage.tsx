import { useLocation, useSearchParams } from "react-router-dom";
import { EmptyState, number, StatePanel, time, useResource } from "./components";
import { navigationState } from "./insightNavigation";
import { keywordTerm, reviewLexicalApi, type LexicalDay } from "./reviewLexicalApi";
import "./GameKeywordsPage.css";

type Props = { appId: number; days: 7 | 30; snapshotId?: string; term?: string | null;
  onTermChange?: (term: string | null, snapshotId?: string) => void };
const unavailable: Record<string, string> = {
  NOT_CONFIGURED: "어절 집계 자료가 아직 연결되지 않았습니다.", PENDING_CONTRACT: "어절 집계 조회를 준비하고 있습니다.",
  PERMISSION_UNCONFIRMED: "어절 집계 조회 권한을 확인할 수 없습니다.", SNAPSHOT_INVALID: "게시된 리뷰 자료의 검증이 필요합니다.",
  SOURCE_UNAVAILABLE: "리뷰 원천을 조회할 수 없습니다.", SOURCE_ERROR: "리뷰 원천을 조회할 수 없습니다.",
  NOT_ANALYZED: "조회할 게시 스냅샷이 없습니다.", NO_DATA: "어절 집계에 사용할 게시 자료가 없습니다.",
  LIMIT_EXCEEDED: "원천 크기 또는 어절 종류 한도를 초과해 집계를 제공하지 않습니다.",
};
const percent = (value: number | null) => value === null ? "미제공" : number(value) + "%";

function DailyChart({ daily, selected }: { daily: LexicalDay[]; selected: string | null }) {
  const maximum = Math.max(0, ...daily.map(day => day.reviewCount));
  const step = 880 / daily.length, scale = Math.max(1, maximum);
  return <figure className="keyword-chart">
    <figcaption>작성일 기준 일별 리뷰 수 · KST{selected ? ` · 선택 어절: ${selected}` : " · 표의 어절을 선택하면 등장 리뷰 수도 표시합니다."}</figcaption>
    <svg viewBox="0 0 960 245" role="img" aria-label="일별 리뷰 작성 수와 선택 어절 등장 수">
      <text x="32" y="30" textAnchor="end">{number(maximum)}</text>
      <line x1="40" x2="920" y1="195" y2="195" stroke="var(--border-default)" />
      {daily.map((day, index) => {
        const height = day.reviewCount / scale * 160;
        const termHeight = (day.termReviewCount ?? 0) / scale * 160;
        const x = 40 + index * step;
        return <g key={day.date}>
          <title>{day.date}: 작성 리뷰 {day.reviewCount}개{selected ? `, ${selected} 등장 ${day.termReviewCount}개` : ""}</title>
          <rect x={x + step * .12} y={195 - height} width={step * .76} height={height} fill="var(--text-muted)" opacity={day.completeDay ? .6 : .3} />
          {selected && <rect x={x + step * .3} y={195 - termHeight} width={step * .4} height={termHeight} fill="var(--accent-primary)" />}
          {(daily.length <= 8 || index % 5 === 0 || index === daily.length - 1) && <text x={x + step / 2} y="220" textAnchor="middle">{day.date.slice(5).replace("-", "/")}</text>}
        </g>;
      })}
    </svg>
    <p className="chart-caption">회색은 작성 리뷰 수, 색상 막대는 선택 어절이 등장한 리뷰 수입니다. 옅은 회색은 하루 중 일부 시간만 포함한 날짜이며, 수집 완전성을 뜻하지 않습니다.</p>
  </figure>;
}

/** Public source aggregates only; the enclosing game page supplies navigation and scope. */
export function GameKeywordsPanel({ appId, days, snapshotId, term, onTermChange }: Props) {
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const sourceSnapshot = snapshotId ?? params.get("snapshotId") ?? undefined;
  const rawTerm = term === undefined ? params.get("keywordTerm") : term;
  let selected: string | null = null, invalidTerm = false;
  try { selected = keywordTerm(rawTerm); } catch { invalidTerm = true; }
  const resource = useResource(`review-words:${appId}:${days}:${sourceSnapshot ?? "current"}:${invalidTerm ? "invalid" : selected ?? "none"}`,
    signal => invalidTerm ? Promise.resolve(null) : reviewLexicalApi.view({ appId, days, snapshotId: sourceSnapshot, term: selected }, signal));
  const view = resource.data;
  function select(next: string | null) {
    const pinned = view?.snapshotId ?? sourceSnapshot;
    if (onTermChange) { onTermChange(next, pinned); return; }
    const nextParams = new URLSearchParams(params);
    if (next) nextParams.set("keywordTerm", next); else nextParams.delete("keywordTerm");
    if (pinned) nextParams.set("snapshotId", pinned);
    setParams(nextParams, { state: navigationState(location.state) });
  }

  if (invalidTerm) return <section className="trend-chart-panel keyword-panel" aria-label="어절 선택 확인">
    <h2>선택한 어절을 확인해 주세요.</h2>
    <p role="alert">한글·영문 2~32자의 한 어절만 선택할 수 있습니다. 일반어 제외 기준에 해당하는 표현도 조회하지 않습니다.</p>
    <button className="back-button" onClick={() => select(null)}>어절 선택 지우기</button>
  </section>;
  return <section className="keyword-panel" aria-labelledby="keyword-panel-title">
    <h2 id="keyword-panel-title">리뷰 어절 등장 빈도</h2>
    <p>같은 어절이 한 리뷰에서 여러 번 나와도 한 번만 셉니다. 의미·중요도·감성이나 원인을 판독하는 지표는 아닙니다.</p>
    <StatePanel loading={resource.loading} error={resource.error} retry={resource.retry} />
    {view && (view.sourceCoverage === "UNAVAILABLE" ? <EmptyState title="어절 집계 데이터 없음" message={unavailable[view.state] ?? "어절 집계 범위를 확인할 수 없습니다."}>
      <p>{view.message}</p><button className="back-button" onClick={resource.retry}>집계 다시 확인</button>
    </EmptyState> : <>
      <div className="trend-chart-panel">
        <p>{view.sourceCoverage === "PARTIAL" ? "일부 수집 표본" : "해당 수집 조건의 완전 수집 표본"} · 원문 작성일(createdAt) 기준 · KST</p>
        <p>집계 기간 {time(view.window!.from)} ~ {time(view.window!.to)} 미만</p>
        <p className="chart-caption">스냅샷 생성 {time(view.asOf)} · 보관 범위 {time(view.availableWindow!.from)} ~ {time(view.availableWindow!.to)} 미만</p>
        {!view.currentWindowCovered && <p role="status">요청한 {days}일 중 보관된 기간만 포함했습니다.</p>}
        <dl className="keyword-counts">
          <div><dt>선택 기간 원문 리뷰</dt><dd>{number(view.currentReviews)}개</dd></div>
          <div><dt>보관된 스냅샷 원문 리뷰</dt><dd>{number(view.totalReviews)}개</dd></div>
          <div><dt>직전 {days}일 원문 리뷰</dt><dd>{view.previousReviews === null ? "미제공" : number(view.previousReviews) + "개"}</dd></div>
        </dl>
        <p>판독 성공·실패·보류·빈 예측과 관계없이 집계하며, 분모는 같은 기간의 고유 원문 리뷰 {number(view.currentReviews)}개입니다.</p>
        {view.comparisonState === "BASELINE_UNAVAILABLE" && <p>이전 기간이 보관 범위에 없어 이전 건수와 새 등장 여부는 미제공입니다.</p>}
        {view.comparisonState === "EMPTY_BASELINE" && <p>보관된 이전 표본은 0개입니다. 이전 비율과 새 등장 여부를 판단하지 않습니다.</p>}
        {view.comparisonState === "SAMPLE_COMPARISON" && <p>같은 길이의 이전 보관 표본과 비교합니다. 전체 여론의 증가·감소나 시장 유행을 뜻하지 않습니다.</p>}
        <p className="chart-caption">고정 스냅샷 {view.snapshotId}</p>
      </div>
      <section className="trend-chart-panel" aria-labelledby="keyword-table-title">
        <h3 id="keyword-table-title">현재 표본의 상위 어절 · 최대 30개</h3>
        {view.terms.length === 0 ? <EmptyState title="표시할 어절 없음" message={view.currentReviews === 0 ? "확보된 현재 기간에 작성된 원문 리뷰가 0개입니다. Steam 전체의 작성 수를 뜻하지 않습니다." : "고정 제외 기준을 통과한 어절이 없습니다. 리뷰나 의견이 없다는 뜻은 아닙니다."} /> :
          <div className="keyword-table-wrap"><table className="game-table"><caption>같은 기간 원문 리뷰를 분모로 한 어절별 등장 비율</caption>
            <thead><tr><th>어절 선택</th><th>현재 등장 리뷰</th><th>현재 표본 비율</th><th>이전 등장 리뷰</th><th>이전 표본 비율</th><th>표본 비교</th></tr></thead>
            <tbody>{view.terms.map(row => <tr key={row.term}>
              <th scope="row"><button className="back-button" aria-pressed={view.selectedTerm === row.term} onClick={() => select(row.term)}>{row.term}</button></th>
              <td>{number(row.reviewCount)}개</td><td>{percent(row.sharePercent)}</td>
              <td>{row.previousReviewCount === null ? "미제공" : number(row.previousReviewCount) + "개"}</td><td>{percent(row.previousSharePercent)}</td>
              <td>{row.newInSample === null ? "판단하지 않음" : row.newInSample ? "이전 표본 미등장" : "이전 표본에도 등장"}</td>
            </tr>)}</tbody>
          </table></div>}
      </section>
      <section className="trend-chart-panel" aria-labelledby="keyword-daily-title">
        <h3 id="keyword-daily-title">일별 작성 수와 어절 등장</h3>
        {view.selectedTerm && <p>선택 어절: <strong>{view.selectedTerm}</strong> <button className="back-button" onClick={() => select(null)}>어절 선택 지우기</button></p>}
        <DailyChart daily={view.daily} selected={view.selectedTerm} />
        <div className="keyword-table-wrap"><table className="game-table"><caption>작성일별 집계 상세 · KST</caption>
          <thead><tr><th>날짜</th><th>작성 리뷰</th><th>선택 어절 등장 리뷰</th><th>날짜 포함 범위</th></tr></thead>
          <tbody>{view.daily.map(day => <tr key={day.date}><th scope="row">{day.date}</th><td>{number(day.reviewCount)}개</td>
            <td>{day.termReviewCount === null ? "어절 선택 후 표시" : number(day.termReviewCount) + "개"}</td><td>{day.completeDay ? "하루 전체" : "하루 일부"}</td></tr>)}</tbody>
        </table></div>
      </section>
      {view.limitations.length > 0 && <section className="trend-chart-panel" aria-label="어절 집계 기준과 한계"><h3>집계 기준과 한계</h3><ul>{view.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul></section>}
    </>)}
  </section>;
}
