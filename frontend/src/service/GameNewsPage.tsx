import { EmptyState, number, StatePanel, time, useResource } from "./components";
import { gameNewsApi } from "./gameNewsApi";
import "./GameNewsPage.css";

/** The host page owns game navigation and the selected period. No provider request is made here. */
export function GameNewsPanel({ appId, days }: { appId: number; days: 7 | 30 }) {
  const valid = Number.isSafeInteger(appId) && appId > 0 && appId <= 4294967295 && [7, 30].includes(days);
  const resource = useResource(`game-news:${appId}:${days}`, signal => valid
    ? gameNewsApi.view(appId, days, signal) : Promise.resolve(null));
  if (!valid) return null;
  const view = resource.data;
  const missing = view?.state === "NOT_CONFIGURED" || view?.state === "NO_SNAPSHOT";
  return <section className="trend-chart-panel game-news-panel" aria-label="날짜 있는 Steam 게임 공지">
    <h2>Steam 게임 공지</h2>
    <p className="chart-caption">공식 공지 피드에 게시된 날짜와 내용입니다. 공지가 리뷰·CCU 변화의 원인인지는 판정하지 않습니다.</p>
    <StatePanel loading={resource.loading} error={resource.error} retry={resource.retry} />
    {view && (missing ? <EmptyState title="게임 공지 미제공" message={view.state === "NOT_CONFIGURED"
      ? "공지 자료 연결을 준비 중입니다." : "이 게임의 공지 수집 자료가 아직 게시되지 않았습니다."}>
      <p>확인되지 않은 공지를 0개로 표시하지 않습니다.</p>
      <button className="back-button" onClick={resource.retry}>공지 자료 다시 확인</button>
    </EmptyState> : <>
      <p className="chart-caption">자료 수집 기준 {time(view.asOf)} · 최근 {view.days}일</p>
      <p className="chart-caption">게시 범위 {time(view.window?.from)} ~ {time(view.window?.to)} 미만</p>
      <p className="game-news-scope">제한된 공식 공지 표본 · 전체 공지·패치 이력이 아닙니다.</p>
      {view.state === "PARTIAL" && <p role="status">수집이 일부만 완료되어 확보한 공지만 표시합니다.</p>}
      {view.events?.length ? <>
        <p>선택 기간 표본의 공지 {number(view.events.length)}개</p>
        <ol className="game-news-list">
          {view.events.map(event => <li key={event.id}>
            <article>
              <p className="chart-caption">게시 <time dateTime={event.publishedAt}>{time(event.publishedAt)}</time></p>
              <h3><a href={event.url} target="_blank" rel="noopener noreferrer">{event.title}<span className="game-news-external"> · 원문 열기</span></a></h3>
              {event.summary && <p className="game-news-summary">{event.summary}</p>}
              <p className="chart-caption">Steam 공식 공지 피드 · 원문에서 전체 내용을 확인할 수 있습니다.</p>
            </article>
          </li>)}
        </ol>
      </> : <p role="status">선택 기간의 수집 표본에서 공지가 확인되지 않았습니다. 해당 기간의 전체 공지가 0개라는 뜻은 아닙니다.</p>}
      <details className="game-news-method">
        <summary>수집 범위 확인</summary>
        {view.method && <p className="chart-caption">최대 {number(view.method.maxPages)}회 중 {number(view.method.pagesFetched)}회 조회 · 응답 {number(view.method.returnedItems)}개에서 보관 조건에 맞는 표본 {number(view.method.acceptedItems)}개</p>}
        <p className="chart-caption">저장된 공지 자료를 조회합니다. 이 화면을 열거나 기간을 바꾸어도 Steam에 새 수집 요청을 보내지 않습니다.</p>
      </details>
      <ul className="chart-caption">{view.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>
    </>)}
  </section>;
}
