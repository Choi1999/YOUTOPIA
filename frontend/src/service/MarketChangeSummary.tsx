import type { MouseEvent } from "react";
import { marketDecimal, type MarketMetric, type MarketView } from "./marketInsightsApi";

type ValueFormat = (value: string | null, unit?: string) => string;

function available(metrics: MarketMetric[], id: string) {
  return metrics.find(metric => metric.id === id && metric.state === "AVAILABLE" && marketDecimal(metric.value));
}

function direction(value: string) {
  if (!/[1-9]/.test(value)) return 0;
  return value.startsWith("-") ? -1 : 1;
}

function movement(value: string) {
  const sign = direction(value);
  return sign > 0 ? "증가했습니다" : sign < 0 ? "감소했습니다" : "변하지 않았습니다";
}

function comparisonMessage(state: string) {
  if (state === "NO_ELIGIBLE_GAMES") return "관측 조건을 충족한 비교 게임이 없어 기간 변화를 요약하지 않습니다.";
  if (state === "INSUFFICIENT_PAIRED_SLOTS") return "양쪽 기간의 대응 관측이 부족해 변화 방향을 판단할 수 없습니다.";
  if (state === "NOT_REQUESTED") return "이 집계에는 이전 기간 비교가 없습니다.";
  return "기간 비교 지표가 없어 변화 방향을 표시하지 않습니다.";
}

function followSummary(event: MouseEvent<HTMLElement>) {
  const link = (event.target as Element).closest<HTMLAnchorElement>('a[href^="#market-"]');
  if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = document.getElementById(link.hash.slice(1));
  if (!target) return;
  event.preventDefault();
  target.focus({ preventScroll: true });
  target.scrollIntoView?.({ block: "start" });
}

export function MarketChangeSummary({ view, format }: { view: MarketView; format: ValueFormat }) {
  const canCompare = view.state === "READY" && view.coverage.pairedSlots > 0 && ["READY", "ZERO_BASELINE"].includes(view.comparisonState);
  const change = canCompare ? available(view.metrics, "comparison.changeAbsolute") : undefined;
  const rate = view.comparisonState === "READY" ? available(view.metrics, "comparison.changePercent") : undefined;
  const current = canCompare ? available(view.metrics, "comparison.currentMean") : undefined;
  const previous = canCompare ? available(view.metrics, "comparison.previousMean") : undefined;
  const selected = view.selectedGame;
  const gameChange = canCompare && selected && selected.pairedSlots > 0 ? available(selected.metrics, "game.changeAbsolute") : undefined;
  const gameRate = canCompare && selected && selected.pairedSlots > 0 ? available(selected.metrics, "game.changePercent") : undefined;
  const top1 = view.state === "READY" ? available(view.metrics, "concentration.top1Percent") : undefined;
  const top3 = view.state === "READY" ? available(view.metrics, "concentration.top3Percent") : undefined;
  const total = view.state === "READY" ? available(view.metrics, "ccu.meanTotal") : undefined;
  const hasZeroTotal = total?.value !== null && total?.value !== undefined && direction(total.value) === 0;
  const differs = change?.value !== null && change?.value !== undefined && gameChange?.value !== null && gameChange?.value !== undefined
    ? direction(change.value) !== direction(gameChange.value) : false;

  return <section className="trend-chart-panel" aria-labelledby="market-change-title" onClick={followSummary}>
    <h2 id="market-change-title">이번 관측에서 확인할 변화</h2>
    <p className="chart-caption">{view.tagName} · {view.windowDays}일 저장 집계 · 실행 {view.runId}</p>
    <p>대상 {view.coverage.targetGames}개 중 관측 조건을 충족한 {view.coverage.eligibleGames}개 게임 기준입니다.
      {view.coverage.excludedGames > 0 && <> 제외된 {view.coverage.excludedGames}개 게임의 규모와 변화는 알 수 없습니다.</>}
      {" "}<a href="#market-coverage">집계 범위 확인</a>
    </p>
    <div className="insight-metric-grid">
      <article className="insight-metric-card">
        <h3>같은 게임군의 기간 변화</h3>
        {change?.value !== null && change?.value !== undefined ? <>
          <p>대응 관측 시점 {view.coverage.pairedSlots}개에서 평균 합산 동시접속자 수는 <strong>{movement(change.value)}</strong>.
            {" "}절대 증감 {format(change.value, "명")}{rate && <> · 증감률 {format(rate.value, "%")}</>}.
          </p>
          {current && previous && <p>이전 {format(previous.value, "명")} → 현재 {format(current.value, "명")}.</p>}
          {view.comparisonState === "ZERO_BASELINE" && <p>이전 비교 평균은 실제 0명입니다. 0을 기준으로 한 증감률은 계산하지 않습니다.</p>}
        </> : <p>{view.state === "INSUFFICIENT_COMPLETE_SLOTS" ? "같은 시각의 공통 관측이 부족해 게임군 변화를 요약하지 않습니다." : comparisonMessage(view.comparisonState)}</p>}
        <a href="#market-comparison">기간 비교 통계 확인</a>
      </article>
      <article className="insight-metric-card">
        <h3>선택 게임과 게임군의 움직임</h3>
        {!selected ? <p>비교 게임을 선택하면 같은 게임군과 변화 방향을 함께 확인할 수 있습니다.</p>
          : gameChange?.value !== null && gameChange?.value !== undefined ? <>
            <p>{selected.gameName}의 대응 시점 평균 동시접속자 수는 <strong>{movement(gameChange.value)}</strong>.
              {" "}절대 증감 {format(gameChange.value, "명")}{gameRate && <> · 증감률 {format(gameRate.value, "%")}</>}.
            </p>
            {change?.value !== null && change?.value !== undefined && <p>{differs ? "선택 게임과 포함 게임군의 변화 방향이 다릅니다." : "선택 게임과 포함 게임군의 변화 방향이 같습니다."}</p>}
          </> : <p>{selected.gameName}의 대응 시점 비교가 없어 게임군과의 변화 방향을 판단할 수 없습니다.</p>}
        <a href={selected ? "#market-selected-game" : "#market-benchmarks"}>게임별 통계 확인</a>
      </article>
      <article className="insight-metric-card">
        <h3>상위 게임에 모인 접속 규모</h3>
        {top1 || top3 ? <p>포함 게임군의 평균 합산 동시접속자 수 중 {top1 && <>상위 한 게임 {format(top1.value, "%")}</>}
          {top1 && top3 && " · "}{top3 && <>상위 최대 세 게임 {format(top3.value, "%")}</>}입니다.</p>
          : <p>{hasZeroTotal ? "관측된 평균 합산 동시접속자 수는 실제 0명입니다. 이를 분모로 한 상위 게임 비중은 계산하지 않습니다." : "상위 게임 비중을 계산할 자료가 없습니다. 미제공을 0%로 표시하지 않습니다."}</p>}
        <a href="#market-distribution">규모와 비중 통계 확인</a>
      </article>
    </div>
    <h3>추가 확인할 점</h3>
    <ul>
      <li>{differs ? "게임군 합계와 선택 게임의 방향이 다른 이유는 이 통계만으로 알 수 없습니다. 선택 게임과 다른 포함 게임의 대응 시점 통계를 각각 확인해 주세요." : "게임군 합계만으로 각 게임이 함께 움직였다고 판단할 수 없습니다. 게임별 변화와 상위 게임 비중을 함께 확인해 주세요."}</li>
      <li>{view.coverage.excludedGames > 0 ? "제외 게임은 접속자가 0명인 게임이 아닙니다. 집계 범위를 먼저 확인한 뒤 포함 게임군 안에서 해석해 주세요." : "관측에 포함된 게임군의 결과입니다. 태그 전체나 Steam 전체로 확대해 해석하지 않습니다."}</li>
      <li>두 기간의 변화만으로 지속 추세나 원인을 확정할 수 없습니다. 게임 관측과 리뷰를 추가로 볼 때도 자료의 시작·종료 시각을 맞춰 확인해 주세요.</li>
    </ul>
    <p className="chart-caption">저장된 통계를 정리한 요약입니다. 동시접속자 수(CCU)는 고유 이용자 수·매출·유지율을 뜻하지 않습니다.</p>
  </section>;
}
