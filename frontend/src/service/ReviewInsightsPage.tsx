import {useLayoutEffect,useRef,useState} from "react";
import {Link,useSearchParams} from "react-router-dom";
import {ApiError,errorText} from "./api";
import {Frame,number,StatePanel,time,useResource} from "./components";
import {useSession} from "./SessionProvider";
import {reviewInsightsApi,uuid,type InsightAnswer,type InsightContextRequest,type InsightEvidence,type InsightMetric,type InsightPoint,type InsightPrepared,type InsightQuestion,type InsightRequest,type InsightSource,type ReviewInsightView} from "./reviewInsightsApi";

const fallbackQuestions=[{id:"SUMMARY" as const,text:"평가 흐름을 요약해 주세요"},{id:"CAUSES" as const,text:"원인 후보와 한계를 설명해 주세요"},{id:"IMPROVEMENTS" as const,text:"검토할 개선 방향을 제안해 주세요"}];
const stateNames:Record<string,string>={PARTIAL:"확인된 게임의 리뷰 분석 자료만 표시합니다.",NOT_CONFIGURED:"리뷰 분석 자료가 아직 연결되지 않았습니다.",NO_DATA:"선택한 기간의 공개 분석 자료가 없습니다.",NOT_ANALYZED:"수집한 리뷰의 모델 분석이 아직 완료되지 않았습니다.",SNAPSHOT_INVALID:"분석 자료의 무결성을 확인하지 못했습니다.",SOURCE_UNAVAILABLE:"분석 자료를 조회할 수 없습니다."};
const contextError=(error:unknown)=>error instanceof ApiError&&error.code!=="CHAT_REQUEST_IN_PROGRESS"&&(["INSIGHT_CONTEXT_CHANGED","INSIGHT_SNAPSHOT_EXPIRED","INSIGHT_SNAPSHOT_NOT_FOUND"].includes(error.code)||error.status===409||error.status===404);
export function insightError(error:unknown){
 if(contextError(error))return "선택한 분석 묶음 또는 질문에 연결된 관측 자료가 변경됐습니다. 자료를 다시 준비해 주세요.";
 if(error instanceof ApiError&&error.code==="INSIGHT_EVIDENCE_NOT_FOUND")return "질문에 맞는 원문을 찾지 못해 유료 답변을 요청하지 않았습니다.";
 if(error instanceof ApiError&&error.code==="INSIGHT_DATA_NOT_READY")return "질문에 사용할 원문 자료가 아직 준비되지 않았습니다.";
 if(error instanceof ApiError&&error.code==="INVALID_RESPONSE")return "서버 응답을 확인할 수 없습니다. 다른 게임·기간의 답변이나 검증되지 않은 자료는 표시하지 않습니다.";
 return errorText(error);
}
function sourceHref(value:string){try{const u=new URL(value);return u.protocol==="https:"&&["steamcommunity.com","store.steampowered.com"].includes(u.hostname)?u.href:undefined}catch{return undefined}}
const denominator=(m:InsightMetric)=>m.id.startsWith("steam.ccu.")?"관측 지점 "+number(m.denominator)+"개":m.id.startsWith("youtube.")?"기준 시각까지 발견된 연결 영상 "+number(m.denominator)+"개":"수집 리뷰 "+number(m.denominator)+"개";
const unit=(value:string)=>value==="reviews"||value==="videos"?"개":value==="players"?"명":value;
function Evidence({items,prefix="insight-evidence-",title="기본 원문 발췌 · 참고 표본",modelLabels=true}:{items:InsightEvidence[];prefix?:string;title?:string;modelLabels?:boolean}){
 return <section className="review-evidence" aria-label={title}><h3>{title}</h3><p className="chart-caption">실제 원문의 일부입니다. 모델이 검증한 근거 구간이나 게임 전체 이용자의 의견을 뜻하지 않습니다.</p>
  {items.length===0?<p>표시할 원문 발췌가 없습니다.</p>:<ol>{items.map(e=><li key={e.id} id={prefix+encodeURIComponent(e.id)}><blockquote>{e.quote}</blockquote><p className="chart-caption">{time(e.createdAt)}{modelLabels&&<> · 실험 모델 예측 후보: {e.labels.join(", ")||"빈 예측"}</>}</p>{sourceHref(e.sourceUrl)?<a href={sourceHref(e.sourceUrl)} target="_blank" rel="noopener noreferrer">Steam 리뷰 페이지</a>:<p>원문 링크 미제공</p>}</li>)}</ol>}
 </section>;
}
function SourceFacts({sources,metrics}:{sources:InsightSource[];metrics:InsightMetric[]}){
 return <section className="review-source-facts" aria-label="질문에 연결된 관측 자료"><h4>이 질문에 연결된 관측 자료</h4><p className="chart-caption">기록된 리뷰 메타데이터·처리 건수와 기간 내 실제 관측입니다. 모델의 항목별 감성 예측은 이 사실 목록에 넣지 않습니다.</p>
  {sources.map(s=><article className="review-source-card" key={s.source} aria-label={s.source+" 원천 상태"}><h5>{s.source} · {s.state}</h5><p>{s.note}</p><p className="chart-caption">범위 {time(s.from)} ~ {time(s.to)} 미만 · 관측 {time(s.observedAt)}</p><p className="chart-caption">모집단: {s.population}</p>
   {s.metricIds.length>0?<dl>{s.metricIds.map(id=>{const m=metrics.find(m=>m.id===id)!;return <div key={id}><dt>{m.label}</dt><dd>{number(m.value)}{unit(m.unit)} · 기준 {denominator(m)}</dd></div>})}</dl>:<p>제공되는 관측 수치가 없습니다. 자료 미지원·누락을 영으로 표시하지 않습니다.</p>}
  </article>)}
 </section>;
}
function Points({title,items,answer,prefix}:{title:string;items:InsightPoint[];answer:InsightAnswer;prefix:string}){
 return !items.length?null:<section className="review-answer-section"><h4>{title}</h4><ul>{items.map((p,i)=><li key={i}><p>{p.text}</p>{p.metricIds.map(id=>{const m=answer.metrics.find(m=>m.id===id)!;return <small className="review-reference" key={id}>{m.label}: {number(m.value)}{unit(m.unit)} · 기준 {denominator(m)}</small>})}{p.evidenceIds.map(id=><a className="review-reference" key={id} href={"#"+prefix+encodeURIComponent(id)}>이 질문의 원문 {id}</a>)}</li>)}</ul></section>;
}
type Turn={id:string;input:InsightContextRequest;request?:InsightRequest;prepared?:InsightPrepared;state:"preparing"|"prepared"|"no_match"|"pending"|"complete"|"error"|"unknown";question:string;answer?:InsightAnswer;message?:string;contextChanged?:boolean};
function InsightChat({view}:{view:ReviewInsightView}){
 const session=useSession(),admin=session.status==="authenticated"&&session.identity?.kind==="ADMIN";
 const status=useResource("review-chat-status:"+admin,s=>admin?reviewInsightsApi.status(s):Promise.resolve(null));
 const [turns,setTurns]=useState<Turn[]>([]),[custom,setCustom]=useState(""),[busy,setBusy]=useState(false),[blocked,setBlocked]=useState(false);
 const pending=useRef<AbortController|null>(null),epoch=useRef(0),inflight=useRef(false),paidReady=useRef(false);
 paidReady.current=Boolean(status.data?.available);
 useLayoutEffect(()=>()=>{++epoch.current;pending.current?.abort()},[]);
 // Raw-source preparation is independent of the provider key, model labels and
 // paid budget. Empty/failed/abstained model outputs can still have useful text.
 const canPrepare=admin&&["READY","NOT_ANALYZED"].includes(view.state)&&view.counts.collected>0&&Boolean(view.snapshotId&&view.contextDigest);
 async function ask(questionId:InsightQuestion,question:string,prior?:Turn){
  const text=custom.trim();
  if(!canPrepare||inflight.current||(!prior&&blocked)||!view.snapshotId||!view.contextDigest||(questionId==="CUSTOM"&&!prior&&(!text||Array.from(text).length>400)))return;
  const version=epoch.current,cancel=new AbortController();pending.current=cancel;inflight.current=true;setBusy(true);
  const input=prior?.input??{appId:view.appId,days:view.days,snapshotId:view.snapshotId,contextDigest:view.contextDigest,questionId,...(questionId==="CUSTOM"?{text}:{})};
  let turn:Turn={id:prior?.id??crypto.randomUUID(),input,question,state:prior?.prepared?"prepared":"preparing",prepared:prior?.prepared,request:prior?.request};
  setTurns(old=>[...old.filter(t=>t.id!==turn.id),turn].slice(-8));
  const current=()=>version===epoch.current&&!cancel.signal.aborted;
  const publish=(result:Turn)=>{if(current())setTurns(old=>old.map(t=>t.id===turn.id?result:t));};
  let paidStarted=false;
  try{
   const prepared=prior?.prepared??await reviewInsightsApi.context(input,view,session.identity!.id,cancel.signal);
   if(!current())return;
   turn={...turn,prepared,question:prepared.questionText};
   if(!prepared.answerable){publish({...turn,state:"no_match",message:"질문과 일치하는 원문을 찾지 못했습니다. 유료 API 호출과 호출 예산 차감은 하지 않았습니다. 검색어를 바꾸어 다시 준비할 수 있습니다."});return;}
   if(!paidReady.current){publish({...turn,state:prior?.state==="unknown"?"unknown":"prepared",message:"무료 자료 준비를 마쳤습니다. 현재 유료 답변을 요청할 수 없습니다. 호출 상태를 확인한 뒤 준비된 자료로 직접 요청할 수 있습니다."});return;}
   // Manual receipt reconciliation preserves both digests and the original UUID.
   const request=prior?.request??{...input,requestId:turn.id,answerContextDigest:prepared.answerContextDigest};
   turn={...turn,request,state:"pending"};publish(turn);paidStarted=true;
   const answer=await reviewInsightsApi.answer(request,prepared,session.identity!.id,cancel.signal);
   publish({...turn,state:"complete",answer});if(current())setBlocked(false);
  }catch(error){
   if(!current())return;
   const unknown=paidStarted&&error instanceof ApiError&&(error.status===0||error.code==="CHAT_REQUEST_IN_PROGRESS");
   const changed=contextError(error);
   publish({...turn,state:unknown?"unknown":"error",contextChanged:changed,message:insightError(error)+(unknown?" 처리 결과 미확인: 자동 재전송하지 않습니다.":!paidStarted?" 유료 답변 요청은 시작하지 않았습니다.":"")});
   setBlocked(unknown||changed);
  }finally{if(current()){inflight.current=false;setBusy(false)}}
 }
 return <section className="trend-chart-panel review-chat" aria-labelledby="review-chat-title"><h2 id="review-chat-title">리뷰 인사이트 도우미</h2><p>질문마다 같은 게임·기간의 원문을 다시 고르고 기록된 관측 자료를 연결합니다. 원인 후보는 확인된 인과관계가 아닙니다.</p>
 <p className="chart-caption">먼저 무료로 자료를 준비합니다. 관련 원문이 있고 유료 호출이 가능한 상태일 때 답변을 한 번 요청합니다. 모델이 항목을 예측하지 못한 원문도 검색하며 대화 이력은 전송하지 않습니다.</p>
 {!admin?<p role="status">질문은 관리자 시연 계정에서 이용할 수 있습니다. <Link to="/admin/login" state={{from:"/review-insights?"+new URLSearchParams({appId:String(view.appId),days:String(view.days),...(view.snapshotId?{snapshotId:view.snapshotId}:{})})}}>관리자 로그인</Link></p>:<><p role="status">{status.loading?"유료 호출 가능 상태 확인 중 · 무료 자료 준비는 이용할 수 있습니다.":status.error?insightError(status.error):status.data?.message??"유료 호출 상태 미확인"}</p>{(!status.data?.available||status.error)&&<button className="back-button" disabled={status.loading||busy} onClick={status.retry}>호출 상태 다시 확인</button>}</>}
 <div className="chat-fixed-questions" role="group" aria-label="리뷰 분석 질문">{(status.data?.questions??fallbackQuestions).map(q=><button key={q.id} disabled={!canPrepare||busy||blocked} onClick={()=>{void ask(q.id,q.text)}}>{q.text}</button>)}</div>
 <form onSubmit={e=>{e.preventDefault();void ask("CUSTOM",custom.trim())}}><label htmlFor="review-custom-question">선택한 리뷰 자료에 질문하기</label><textarea id="review-custom-question" value={custom} onChange={e=>setCustom(e.target.value)} rows={3} maxLength={800} disabled={!canPrepare||busy||blocked} placeholder="예: 로딩에 관한 원문과 관측 자료로 어떤 점을 확인할 수 있나요?"/><div className="review-question-footer"><small>{Array.from(custom).length}/400자 · 원문 검색 준비는 무료입니다.</small><button className="primary-action" disabled={!canPrepare||busy||blocked||!custom.trim()||Array.from(custom.trim()).length>400}>질문 보내기</button></div></form>
 <div className="review-turns" aria-live="polite" aria-busy={busy}>{turns.map(t=>{
  const prefix="insight-turn-"+t.id+"-";
  return <article key={t.id}><h3>{t.question}</h3>{t.state==="preparing"&&<p role="status">질문별 원문과 관측 자료를 무료로 준비하고 있습니다.</p>}{t.state==="pending"&&<p role="status">준비된 원문과 관측 자료로 답변을 기다리고 있습니다.</p>}
   {t.message&&<p role={t.state==="no_match"||t.state==="prepared"?"status":"alert"}>{t.message}</p>}
   {t.state==="unknown"&&<><p className="chart-caption">같은 요청 ID와 준비한 자료로 저장된 응답을 확인합니다. 최초 요청이 서버에 접수되지 않았다면 유료 API 호출이 시작되고 호출 한도가 차감될 수 있습니다.</p><button disabled={busy||!canPrepare||!status.data?.available} onClick={()=>{void ask(t.input.questionId,t.question,t)}}>동일 요청으로 다시 확인</button></>}
   {t.state==="prepared"&&<button disabled={busy||!canPrepare||!status.data?.available} onClick={()=>{void ask(t.input.questionId,t.question,t)}}>준비된 자료로 유료 답변 요청</button>}
   {t.contextChanged&&<button disabled={busy} onClick={()=>setBlocked(false)}>질문을 다시 선택해 자료 새로 준비</button>}
   {t.prepared&&<details className="review-question-sources" open><summary>이 질문에 선택된 원문과 관측 자료</summary><p className="chart-caption">검색 방식: {t.prepared.retrievalMode} · 정책: {t.prepared.retrievalPolicy}. 단어 일치와 제한된 동의어 검색 또는 메타데이터 기반 표본이며 의미 검색·전체 의견의 대표성을 보장하지 않습니다.</p><SourceFacts sources={t.prepared.sources} metrics={t.prepared.metrics}/><Evidence items={t.prepared.evidence} prefix={prefix} title="이 질문에 사용한 원문" modelLabels={false}/>{t.prepared.limitations.length>0&&<ul className="chart-caption">{t.prepared.limitations.map((l,i)=><li key={i}>{l}</li>)}</ul>}</details>}
   {t.answer&&<><p className="review-answer-summary">{t.answer.summary}</p><Points title="관측 결과" items={t.answer.observations} answer={t.answer} prefix={prefix}/><Points title="해석" items={t.answer.interpretations} answer={t.answer} prefix={prefix}/><Points title="원인 후보 · 미확정 가설" items={t.answer.causeCandidates} answer={t.answer} prefix={prefix}/><Points title="개선 방향 · 검토 제안" items={t.answer.recommendations} answer={t.answer} prefix={prefix}/><h4>답변의 한계</h4><ul>{t.answer.limitations.map((l,i)=><li key={i}>{l}</li>)}</ul>{t.answer.replayed&&<p className="chart-caption">같은 요청에 저장된 답변입니다.</p>}</>}
  </article>;
 })}</div>
 <p className="chart-caption">게임·기간·분석 묶음 또는 로그인 상태를 바꾸면 이전 대화를 숨기고 새 문맥으로 시작합니다. 실패한 요청은 자동 재시도하지 않습니다.</p></section>;
}
function InsightDetails({view}:{view:ReviewInsightView}){
 const s=useSession();const owner=s.status+":"+(s.identity?.id??"")+":"+(s.identity?.authVersion??"")+":"+(s.identity?.adminGeneration??"")+":"+s.generation;
 return <><section className="trend-chart-panel"><div className="section-heading-row"><div><h2>{view.gameName} · 최근 {view.days}일 리뷰 분석</h2><p>{time(view.window?.from)} ~ {time(view.window?.to)} 미만 · 기준 {time(view.asOf)}</p></div><span className="review-quality-label">{view.qualityStatus==="EXPERIMENTAL"?"실험 모델 예측 · 품질 검토 중":view.qualityStatus}</span></div><div className="review-counts">{[["기간 내 수집 리뷰",view.counts.collected],["분석 완료",view.counts.analyzed],["항목 예측 리뷰",view.counts.labeled],["빈 예측",view.counts.noAspectPredicted],["분석 실패",view.counts.failed],["판정 보류",view.counts.abstained]].map(([label,count])=><div key={label}><span>{label}</span><strong>{number(count as number)}</strong></div>)}</div><p className="chart-caption">빈 예측은 사람이 확인한 ‘평가 없음’이 아닙니다. 같은 리뷰에서 같은 항목의 긍정·부정이 모두 예측되면 양면으로 집계합니다. 실패·보류는 분석 완료 분모에 포함하지 않습니다.</p><details className="review-version"><summary>분석 자료와 모델 버전</summary><dl><dt>분석 묶음</dt><dd>{view.snapshotId}</dd><dt>모델 버전</dt><dd>{view.modelVersion}</dd><dt>분류 기준</dt><dd>{view.taxonomyVersion}</dd><dt>원문 언어</dt><dd>{view.language}</dd></dl></details></section>
 <section className="trend-chart-panel review-model-candidates"><h2>실험 모델의 항목 예측 후보</h2><p>아래 수치는 모델의 검수되지 않은 출력입니다. 실제 이용자 의견 분포나 정확도·긍정 비율을 뜻하지 않으며, 답변의 관측 사실 근거로 전달하지 않습니다.</p><p className="chart-caption">모델 분석 완료 {number(view.counts.analyzed)}개 고유 리뷰 기준입니다. 여러 항목을 평가한 리뷰는 각 항목에 포함됩니다.</p>{view.aspects.length?<div className="review-table-scroll" tabIndex={0} role="region" aria-label="리뷰 항목별 집계 가로 스크롤"><table><caption className="sr-only">세부 항목의 긍정·부정·양면 예측</caption><thead><tr><th>분류 / 평가 항목</th><th>긍정만</th><th>부정만</th><th>양면</th><th>해당 항목 고유 리뷰</th></tr></thead><tbody>{view.aspects.map(a=><tr key={a.leafId}><th scope="row"><small>{a.category}</small>{" "}{a.label}</th><td>{number(a.positiveOnly)}</td><td>{number(a.negativeOnly)}</td><td>{number(a.mixed)}</td><td>{number(a.uniqueReviews)}</td></tr>)}</tbody></table></div>:<p>표시할 세부 항목 예측이 없습니다.</p>}</section>
 <section className="review-limitations trend-chart-panel"><h2>해석할 때 확인할 점</h2><ul>{view.limitations.map((l,i)=><li key={i}>{l}</li>)}<li>난도 평가는 이용자층·숙련도·선호가 다른 체감 의견입니다. 플레이타임만으로 숙련도를 추정하거나 게임 간 절대 난도로 비교하지 않습니다.</li><li>이 자료는 수집한 한국어 리뷰의 일부이며 게임 전체 이용자 비율·매출·인과관계를 확정하지 않습니다.</li></ul></section>
 <InsightChat key={owner+":"+view.appId+":"+view.days+":"+view.snapshotId+":"+view.contextDigest} view={view}/><section className="trend-chart-panel"><p className="chart-caption">아래는 기본 참고 표본입니다. 질문에 사용하는 원문은 모델 예측 성공 여부와 관계없이 별도로 검색해 답변 옆에 표시합니다.</p><Evidence items={view.evidence}/></section></>;
}
export function ReviewInsightsPage(){
 const [params,setParams]=useSearchParams();const raw=params.get("appId")??"",appId=/^[1-9][0-9]{0,9}$/.test(raw)&&Number(raw)<=4294967295?Number(raw):null;
 const days=params.get("days")==="7"?7:30,genre=params.get("genre")??"ALL",snapshot=params.get("snapshotId")??undefined,invalidSnapshot=snapshot!==undefined&&!uuid(snapshot);
 const games=useResource("review-insight-games",s=>reviewInsightsApi.games(s));
 const view=useResource("review-view:"+appId+":"+days+":"+(snapshot??"")+":"+invalidSnapshot,s=>appId&&!invalidSnapshot?reviewInsightsApi.view(appId,days,snapshot,s):Promise.resolve(null));
 const options=(games.data?.games??[]).filter(g=>genre==="ALL"||genre==="UNKNOWN"&&!g.genres.length||g.genres.some(x=>x.id===genre));
 function change(key:string,value:string){const p=new URLSearchParams(params);p.set(key,value);if(key!=="snapshotId")p.delete("snapshotId");if(key==="genre")p.delete("appId");setParams(p);}
 function latest(){const p=new URLSearchParams(params);p.delete("snapshotId");setParams(p);if(!snapshot)view.retry();}
 return <Frame title="리뷰 인사이트"><p className="chart-caption">공개된 실제 분석 자료가 있는 게임만 목록에 표시합니다. Steam 순위·태그·영상 관측과 별도의 리뷰 분석 자료입니다.</p>
 <form className="game-filters review-insight-filters" onSubmit={e=>e.preventDefault()}><label>공식 장르<select value={genre} onChange={e=>change("genre",e.target.value)} disabled={games.loading||!games.data?.games.length}><option value="ALL">전체 공식 장르</option><option value="UNKNOWN">공식 장르 정보 없음</option>{genre!=="ALL"&&genre!=="UNKNOWN"&&!games.data?.genres.some(g=>g.id===genre)&&<option value={genre}>현재 목록에 없는 장르</option>}{games.data?.genres.map(g=><option value={g.id} key={g.id}>{g.name}</option>)}</select></label><label>리뷰 분석 게임<select value={appId??""} onChange={e=>change("appId",e.target.value)} disabled={games.loading||!games.data?.games.length}><option value="">게임을 선택해 주세요</option>{appId&&!options.some(g=>g.appId===appId)&&<option value={appId}>Steam {appId} · 현재 공개 목록에 없음</option>}{options.map(g=><option key={g.appId} value={g.appId}>{g.name}</option>)}</select></label><label>리뷰 분석 기간<select value={days} onChange={e=>change("days",e.target.value)}><option value="7">최근 7일</option><option value="30">최근 30일</option></select></label></form>
 <p className="chart-caption">공식 장르는 Steam 태그나 순위 수집 분류와 다릅니다. 정보가 없는 게임은 ‘공식 장르 정보 없음’으로 구분합니다.</p>
 <StatePanel loading={games.loading} error={games.error} retry={games.retry}/>{games.data&&games.data.state!=="READY"&&<section className="trend-chart-panel" role="status"><h2>{stateNames[games.data.state]??"리뷰 분석 자료를 확인해 주세요."}</h2><p>{games.data.message}</p></section>}
 {games.data?.games.length===0&&<p role="status">공개된 리뷰 분석 게임이 없습니다. 관측 목록의 게임이 모두 분석됐다는 뜻은 아닙니다.</p>}
 {raw&&!appId&&<p role="alert">유효한 Steam 앱 ID를 선택해 주세요.</p>}{invalidSnapshot&&<p role="alert">분석 묶음 주소가 올바르지 않습니다. <button onClick={latest}>최신 분석 자료 보기</button></p>}
 {appId&&!invalidSnapshot&&<><StatePanel loading={view.loading}/>{view.error&&<section className="trend-chart-panel" role="alert"><h2>리뷰 분석 자료를 불러오지 못했습니다.</h2><p>{insightError(view.error)}</p><button className="back-button" onClick={contextError(view.error)?latest:view.retry}>{contextError(view.error)?"최신 분석 자료 보기":"자료 다시 확인"}</button></section>}{view.data&&(view.data.state==="READY"||view.data.state==="NOT_ANALYZED")?<>{view.data.state==="NOT_ANALYZED"&&<section className="trend-chart-panel" role="status"><h2>{stateNames.NOT_ANALYZED}</h2><p>모델 항목 분석을 완료했다고 표시하지 않습니다. 확보된 원문과 메타데이터로 질문 자료를 준비할 수 있습니다.</p></section>}<InsightDetails view={view.data}/></>:view.data&&<section className="trend-chart-panel" role="status"><h2>{stateNames[view.data.state]??"리뷰 분석 상태 미확인"}</h2><p>{view.data.message}</p>{snapshot&&<button className="back-button" onClick={latest}>최신 분석 자료 보기</button>}</section>}</>}
 {!appId&&games.data?.games.length!==0&&!games.loading&&<section className="trend-chart-panel"><h2>게임을 선택해 리뷰 분석을 확인하세요.</h2><p>게임·기간을 고정한 집계와 원문 발췌를 확인하고, 그 자료에 관한 질문을 할 수 있습니다.</p></section>}
 </Frame>;
}
