import type { MouseEvent } from "react";
import { number, time } from "./components";
import type { InsightRecentActivity, InsightReviewPeriodActivity, ReviewInsightView } from "./reviewInsightsApi";
import "./ReviewChangeSummary.css";

function comparable(activity: InsightRecentActivity, period: InsightReviewPeriodActivity) {
  return activity.state === "COMPLETE_FOR_QUERY" && period.currentWindowCovered && period.previousWindowCovered &&
    ["READY", "ZERO_BASELINE"].includes(period.comparisonState) &&
    period.currentCount !== null && period.previousCount !== null && period.changeCount !== null;
}

function comparison(activity: InsightRecentActivity, period: InsightReviewPeriodActivity) {
  if (activity.state === "PARTIAL" || period.comparisonState === "PARTIAL_SOURCE") {
    return "부분 수집 자료라 직전 기간 대비 증가·감소를 요약하지 않습니다.";
  }
  if (!period.currentWindowCovered || period.comparisonState === "CURRENT_WINDOW_PARTIAL") {
    return `최근 ${period.days}일 전체를 덮는 자료가 없어 직전 기간과 비교하지 않습니다.`;
  }
  if (!period.previousWindowCovered || period.comparisonState === "PREVIOUS_WINDOW_UNAVAILABLE") {
    return `직전 ${period.days}일의 수집 범위가 확인되지 않아 증감은 미제공입니다.`;
  }
  if (!comparable(activity, period)) return "직전 기간과 비교할 자료가 없습니다.";

  const previous = number(period.previousCount);
  const change = period.changeCount!;
  if (change === 0) return `직전 ${period.days}일과 같은 ${previous}건입니다. 기간 합계는 같습니다.`;
  return `직전 ${period.days}일 ${previous}건보다 ${number(Math.abs(change))}건 ${change > 0 ? "늘었습니다." : "줄었습니다."}`;
}

function Period({ activity, period }: { activity: InsightRecentActivity; period: InsightReviewPeriodActivity }) {
  const complete = activity.state === "COMPLETE_FOR_QUERY" && period.currentWindowCovered;
  const canCompare = comparable(activity, period);
  const percent = canCompare && period.comparisonState !== "ZERO_BASELINE" ? period.changePercent : null;
  return <article className="review-change-period" aria-label={`${period.days}일 변화 요약`}>
    <h3>최근 {period.days}일</h3>
    <strong>{period.currentCount === null ? "미제공" : `${number(period.currentCount)}건`}</strong>
    <p>{complete ? "조회 조건 안에서 확인한 작성량" : "일부 수집 범위에서 확보한 작성량"}</p>
    <p>{comparison(activity, period)}</p>
    {percent !== null && <p className="chart-caption">직전 기간 대비 {percent > 0 ? "+" : ""}{percent.toLocaleString("ko-KR", { maximumFractionDigits: 1 })}%</p>}
    {canCompare && period.comparisonState === "ZERO_BASELINE" && <p className="chart-caption">직전 기간이 0건이어서 증감률은 계산하지 않습니다.</p>}
    {complete && period.currentCount === 0 && <p className="chart-caption">이 게임·언어·작성 기간의 조회 조건에서 확인된 0건입니다.</p>}
  </article>;
}

export function ReviewChangeSummary({ view, onReference }: {
  view: ReviewInsightView;
  onReference?: (event: MouseEvent<HTMLAnchorElement>) => void;
}) {
  const activity = view.recentActivity;
  const available = activity && activity.state !== "UNAVAILABLE";
  const periods = available ? [7, 30].flatMap(days => activity.periods.filter(period => period.days === days)) : [];
  const changes = available ? periods.filter(period => comparable(activity, period)).map(period => period.changeCount!) : [];
  const opposite = changes.some(change => change > 0) && changes.some(change => change < 0);
  return <section className="trend-chart-panel review-change-summary" aria-label="리뷰 작성량 변화 요약">
    <h2>작성량 변화 요약</h2>
    {available ? <>
      <p className="chart-caption">{view.gameName} · 원문 작성일 기준 · 한국어 리뷰 · 기준 {time(activity.asOf)}</p>
      <div className="review-change-periods">
        {periods.map(period => <Period key={period.days} activity={activity} period={period} />)}
      </div>
      {opposite && <p className="review-change-notice">최근 7일과 30일의 증감 방향이 다릅니다. 지속적인 증가나 감소로 단정하지 말고 일별 분포를 확인하세요.</p>}
    </> : <p>작성일 기준 자료가 없어 최근 7일·30일의 변화를 요약할 수 없습니다. 미제공 자료를 0건으로 표시하지 않습니다.</p>}
    <h3>추가로 확인할 점</h3>
    <ul>
      <li>일별 분포에서 특정 날짜에 작성이 몰렸는지 확인하세요.</li>
      <li>관련 원문에서 어떤 평가가 남았는지 살펴보세요. 작성량만으로 변화의 원인이나 긍정·부정을 판단하지 않습니다.</li>
    </ul>
    <nav className="review-change-links" aria-label="작성량 요약의 근거 확인">
      <a href="#review-recent-activity" onClick={onReference}>최근 작성 현황·수집 범위 확인</a>
      <a href="#review-source-excerpts" onClick={onReference}>{view.evidence.length ? "원문 발췌 확인" : "원문 제공 상태 확인"}</a>
    </nav>
  </section>;
}
