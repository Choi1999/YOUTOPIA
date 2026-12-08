import {fireEvent,render,screen,waitFor,within} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {RecentReviewActivity} from "./ReviewInsightsPage";
import {ServiceApp} from "./ServiceApp";
import {ApiError,serviceApi} from "./api";
import {reviewInsightsApi,validateInsightPrepared,validateInsightView,type InsightContextRequest,type InsightPrepared,type InsightRecentActivity,type ReviewInsightView} from "./reviewInsightsApi";

const day=86400000,cutoff=Date.parse("2026-11-30T05:00:00Z"),iso=(ms:number)=>new Date(ms).toISOString();
const snapshot="12345678-1234-4234-8234-123456789abc";
function activityView({zero=false,complete=false}:{zero?:boolean;complete?:boolean}={}):ReviewInsightView{
 const count=zero?0:5,from=cutoff-7*day,availableFrom=cutoff-(complete?60:7)*day;
 const daily:InsightRecentActivity["daily"]=[];
 for(let start=Math.floor((from+9*3600000)/day)*day-9*3600000;start<cutoff;start+=day){
  const window={from:iso(Math.max(start,from)),to:iso(Math.min(start+day,cutoff))};
  daily.push({date:iso(start+9*3600000).slice(0,10),window,count:zero?0:daily.length===0?2:start+day>=cutoff?3:0,completeDay:start>=from&&start+day<=cutoff});
 }
 const periods:InsightRecentActivity["periods"]=[7,30].map(days=>{
  const currentCount=zero?0:days===7?5:complete?9:5,previousCount=complete?(days===7?0:3):null;
  return {days:days as 7|30,currentWindow:{from:iso(cutoff-days*day),to:iso(cutoff)},previousWindow:{from:iso(cutoff-2*days*day),to:iso(cutoff-days*day)},currentCount,previousCount,
   currentWindowCovered:cutoff-days*day>=availableFrom,previousWindowCovered:complete,
   comparisonState:!complete?(days===7?"PREVIOUS_WINDOW_UNAVAILABLE":"CURRENT_WINDOW_PARTIAL"):previousCount===0?"ZERO_BASELINE":"READY",
   changeCount:complete?currentCount-previousCount!:null,changePercent:complete&&previousCount!>0?(currentCount-previousCount!)*100/previousCount!:null};
 });
 return {state:zero?"NO_DATA":"READY",message:"작성일 범위 자료",appId:570,gameName:"Test Arena",snapshotId:snapshot,contextDigest:"a".repeat(64),days:7,
  // Publication cutoff differs from the snapshot generation time on purpose.
  asOf:"2026-12-01T01:00:00Z",window:{from:iso(from),to:iso(cutoff)},genres:[],language:"korean",qualityStatus:"EXPERIMENTAL",modelVersion:"m",taxonomyVersion:"v0.6",
  counts:{collected:count,analyzed:zero?0:3,labeled:zero?0:2,noAspectPredicted:zero?0:1,failed:zero?0:1,abstained:zero?0:1},aspects:[],metrics:[],evidence:[],limitations:[],
  recentActivity:{state:complete?"COMPLETE_FOR_QUERY":"PARTIAL",timeBasis:"REVIEW_CREATED_AT",timezone:"Asia/Seoul",asOf:iso(cutoff),availableWindow:{from:iso(availableFrom),to:iso(cutoff)},periods,daily,limitations:["원문 작성일 기준 고유 리뷰입니다."]}};
}
function numericContext(view:ReviewInsightView,questionId:"REVIEW_ACTIVITY"|"CUSTOM"="REVIEW_ACTIVITY"){
 const request:InsightContextRequest={appId:570,days:7,snapshotId:snapshot,contextDigest:view.contextDigest!,questionId,...(questionId==="CUSTOM"?{text:"최근 리뷰 수가 몇 개인가요?"}:{})};
 const id="reviews.published.currentWindow",value=view.counts.collected;
 const context:InsightPrepared={...request,answerContextDigest:"f".repeat(64),questionText:request.text??"최근 리뷰 추이",retrievalPolicy:"observed-review-activity-v1",retrievalMode:"OBSERVED_REVIEW_ACTIVITY_METRICS",answerable:true,evidence:[],
  metrics:[{id,label:"작성일 기준 리뷰",value,unit:"reviews",denominator:value}],sources:[{source:"STEAM_REVIEW_PUBLICATION",state:view.recentActivity!.state,from:view.window!.from,to:view.window!.to,observedAt:null,population:"SNAPSHOT_SCOPED_DISTINCT_REVIEW_PUBLICATIONS_BY_CREATED_AT",metricIds:[id],note:"지정한 한국어 리뷰의 작성 기간 범위입니다."}],limitations:["전체 Steam 의견으로 일반화하지 않습니다."]};
 return {request,context};
}
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();vi.unstubAllEnvs()});

it("validates publication-date buckets and includes failed/abstained reviews in the raw count",()=>{
 const view=activityView();expect(validateInsightView(view,570,7)).toBe(view);
 expect(view.recentActivity!.daily.reduce((sum,d)=>sum+d.count,0)).toBe(5);
 expect(view.recentActivity!.daily[0]).toMatchObject({date:"2026-11-23",count:2,completeDay:false});
 expect(view.recentActivity!.periods[0]).toMatchObject({currentCount:5,previousCount:null});
 const legacy={...view,recentActivity:undefined};expect(validateInsightView(legacy,570,7)).toBe(legacy);
});
it("rejects date drift, false zero previous counts and unsupported growth in partial sources",()=>{
 for(const change of [
  (v:ReviewInsightView)=>{v.recentActivity!.asOf=v.asOf;},
  (v:ReviewInsightView)=>{v.recentActivity!.daily[0].date="2026-11-24";},
  (v:ReviewInsightView)=>{v.recentActivity!.daily[0].count=-1;},
  (v:ReviewInsightView)=>{v.recentActivity!.periods[0].previousCount=0;},
  (v:ReviewInsightView)=>{v.recentActivity!.periods[0].changePercent=50;},
  (v:ReviewInsightView)=>{v.counts.collected=3;},
 ]){const view=activityView();change(view);expect(()=>validateInsightView(view,570,7)).toThrow(ApiError);}
});
it("accepts query-complete comparisons while keeping a zero-baseline percentage unavailable",()=>{
 const view=activityView({complete:true});expect(validateInsightView(view,570,7)).toBe(view);
 expect(view.recentActivity!.periods[0]).toMatchObject({comparisonState:"ZERO_BASELINE",previousCount:0,changeCount:5,changePercent:null});
 expect(view.recentActivity!.periods[1]).toMatchObject({comparisonState:"READY",currentCount:9,previousCount:3,changeCount:6,changePercent:200});
 view.recentActivity!.periods[0].changePercent=0;expect(()=>validateInsightView(view,570,7)).toThrow(ApiError);
});
it("renders observed zero separately from unavailable comparisons and marks clipped KST days",()=>{
 render(<RecentReviewActivity view={activityView({zero:true})}/>);
 const week=screen.getByLabelText("최근 7일 작성 리뷰"),month=screen.getByLabelText("최근 30일 작성 리뷰");
 expect(within(week).getByText("0개")).toBeVisible();expect(within(week).getByText("직전 7일: 미제공")).toBeVisible();
 expect(within(week).getByText("증감: 미제공 · 증감률: 미제공")).toBeVisible();expect(within(month).getByText("확보 범위만 포함 · 기간 일부")).toBeVisible();
 expect(screen.getByRole("img",{name:"일별 작성 리뷰 수 (KST)"})).toBeVisible();
 expect(screen.getByText("2026-11-23: 0개 · 하루 일부 포함")).toBeInTheDocument();
 expect(screen.getByText(/분석 실패·판정 보류 리뷰도 작성 수에 포함/)).toBeVisible();
});
it("shows server-provided comparison values only inside the stated complete query scope",()=>{
 render(<RecentReviewActivity view={activityView({complete:true})}/>);
 expect(screen.getByText(/해당 조회 조건 완전 수집/)).toBeVisible();
 expect(within(screen.getByLabelText("최근 7일 작성 리뷰")).getByText("증감: +5개 · 증감률: 미제공")).toBeVisible();
 expect(within(screen.getByLabelText("최근 30일 작성 리뷰")).getByText("증감: +6개 · 증감률: +200%")).toBeVisible();
});
it("does not present an absent activity contract as a measured zero",()=>{
 render(<RecentReviewActivity view={{...activityView(),recentActivity:undefined}}/>);
 expect(screen.getByText("작성일별 집계 미제공")).toBeVisible();expect(screen.queryByRole("img")).toBeNull();expect(screen.queryByText("0개")).toBeNull();
});
it("allows excerpt-free numeric questions only with the explicitly scoped observed publication source",()=>{
 const view=activityView({zero:true});
 for(const id of ["REVIEW_ACTIVITY","CUSTOM"] as const){const {request,context}=numericContext(view,id);expect(validateInsightPrepared(context,request,view)).toBe(context);}
 const {request,context}=numericContext(view);
 const cases=[{...context,retrievalMode:"QUESTION_LEXICAL"},{...context,metrics:[{...context.metrics[0],value:100}]},{...context,sources:[{...context.sources[0],state:"COMPLETE_FOR_QUERY"}]},{...context,sources:[{...context.sources[0],observedAt:view.window!.to}]},{...context,metrics:[],sources:[{...context.sources[0],metricIds:[]}]}];
 for(const invalid of cases)expect(()=>validateInsightPrepared(invalid,request,view)).toThrow(ApiError);
 expect(()=>validateInsightPrepared({...context,questionId:"CAUSES"},{...request,questionId:"CAUSES"},view)).toThrow(ApiError);
 expect(()=>validateInsightPrepared(context,request,{...view,recentActivity:undefined})).toThrow(ApiError);
});
it("keeps scoped zero counts visible and uses the feature flag independently of paid provider readiness",async()=>{
 sessionStorage.clear();vi.stubGlobal("BroadcastChannel",undefined);vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED","false");
 vi.spyOn(serviceApi,"me").mockResolvedValue({kind:"ADMIN",id:"11111111-1111-4111-8111-111111111111",emailVerified:false,authVersion:"1",adminGeneration:"2"});
 vi.spyOn(serviceApi,"chatStatus").mockResolvedValue({available:false,state:"NOT_CONFIGURED",message:"소개 챗봇 준비 중"});
 const view=activityView({zero:true}),{context}=numericContext(view);
 vi.spyOn(reviewInsightsApi,"games").mockResolvedValue({state:"READY",games:[],genres:[],message:"준비된 목록"});
 vi.spyOn(reviewInsightsApi,"view").mockResolvedValue(view);
 const status={available:false,activityAvailable:false,state:"NOT_CONFIGURED",message:"관측 자료 준비 가능",questions:[{id:"SUMMARY" as const,text:"평가 흐름 요약"},{id:"REVIEW_ACTIVITY" as const,text:"최근 리뷰 추이"}],accessPolicy:"ADMIN_REVIEW_INSIGHTS",maxCustomTextLength:400};
 vi.spyOn(reviewInsightsApi,"status").mockResolvedValue(status);
 vi.spyOn(reviewInsightsApi,"context").mockResolvedValue(context);
 vi.spyOn(reviewInsightsApi,"answer").mockImplementation(async request=>({...request,replayed:false,basis:"GAME_REVIEW_SNAPSHOT",summary:"이 작성 기간에서 확인한 리뷰는 0개입니다.",retrievalPolicy:context.retrievalPolicy,retrievalMode:context.retrievalMode,sources:context.sources,observations:[{text:"작성일 범위의 관측 건수입니다.",evidenceIds:[],metricIds:[context.metrics[0].id]}],interpretations:[],causeCandidates:[],recommendations:[],limitations:context.limitations,evidence:[],metrics:context.metrics}));
 window.history.replaceState({},"","/review-insights?appId=570&days=7");render(<ServiceApp/>);
 fireEvent.click(await screen.findByRole("link",{name:"최근 작성 현황·수집 범위 확인"}));
 expect(await screen.findByRole("heading",{name:"최근 리뷰 작성 현황"})).toBeVisible();
 const button=await screen.findByRole("button",{name:"최근 리뷰 추이"});await waitFor(()=>expect(button).not.toBeDisabled());
 expect(screen.getByRole("button",{name:"평가 흐름 요약"})).toBeDisabled();expect(screen.getByLabelText("선택한 리뷰 자료에 질문하기")).toBeDisabled();
 fireEvent.click(button);fireEvent.click(await screen.findByText("이 질문에 선택된 원문과 관측 자료"));
 expect(await screen.findByText(/작성일 기준 관측 수와 수집 범위로 설명/)).toBeVisible();
 const questionSources=screen.getByText("이 질문에 선택된 원문과 관측 자료").closest("details")!;
 expect(within(questionSources).queryByText("표시할 원문 발췌가 없습니다.")).toBeNull();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
 expect(screen.getByRole("button",{name:"준비된 관측 자료로 답변 보기"})).toBeDisabled();
 vi.mocked(reviewInsightsApi.status).mockResolvedValue({...status,activityAvailable:true,message:"작성 수 답변 활성화 · 생성형 제공자 미설정"});
 fireEvent.click(screen.getByRole("button",{name:"호출 상태 다시 확인"}));await screen.findByText("작성 수 답변 활성화 · 생성형 제공자 미설정");
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();fireEvent.click(screen.getByRole("button",{name:"준비된 관측 자료로 답변 보기"}));
 expect(await screen.findByText("이 작성 기간에서 확인한 리뷰는 0개입니다.")).toBeVisible();expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);
});
