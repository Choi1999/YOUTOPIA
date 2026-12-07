import {ApiError, serviceApi} from "./api";

export type InsightGenre = {id:string;name:string};
export type InsightGame = {appId:number;name:string;genres:InsightGenre[];snapshotId:string;asOf:string;reviewCount:number;qualityStatus:string};
export type InsightGameList = {state:string;games:InsightGame[];genres:InsightGenre[];message:string};
export type InsightMetric = {id:string;label:string;value:number;unit:string;denominator:number};
export type InsightEvidence = {id:string;reviewId:string;quote:string;start:number;end:number;textSha256:string;createdAt:string;labels:string[];sourceUrl:string};
export type InsightCounts = {collected:number;analyzed:number;labeled:number;noAspectPredicted:number;failed:number;abstained:number};
export type InsightAspect = {leafId:string;label:string;category:string;positiveOnly:number;negativeOnly:number;mixed:number;uniqueReviews:number};
export type InsightParentAspect = {parentId:string;label:string;positiveOnly:number;negativeOnly:number;mixed:number;uniqueReviews:number};
export type InsightActivityWindow = {from:string;to:string};
export type InsightReviewPeriodActivity = {days:7|30;currentWindow:InsightActivityWindow;previousWindow:InsightActivityWindow;
 currentCount:number|null;previousCount:number|null;currentWindowCovered:boolean;previousWindowCovered:boolean;
 comparisonState:"CURRENT_WINDOW_PARTIAL"|"PREVIOUS_WINDOW_UNAVAILABLE"|"PARTIAL_SOURCE"|"UNAVAILABLE"|"READY"|"ZERO_BASELINE";
 changeCount:number|null;changePercent:number|null};
export type InsightReviewDailyActivity = {date:string;window:InsightActivityWindow;count:number;completeDay:boolean};
export type InsightRecentActivity = {state:"PARTIAL"|"COMPLETE_FOR_QUERY"|"UNAVAILABLE";timeBasis:"REVIEW_CREATED_AT";timezone:"Asia/Seoul";
 asOf:string|null;availableWindow:InsightActivityWindow|null;periods:InsightReviewPeriodActivity[];daily:InsightReviewDailyActivity[];limitations:string[]};
export type ReviewInsightView = {state:string;appId:number;gameName:string|null;snapshotId:string|null;contextDigest:string|null;days:number;asOf:string|null;
 window:{from:string;to:string}|null;genres:InsightGenre[];language:string;qualityStatus:string|null;modelVersion:string|null;taxonomyVersion:string|null;
 counts:InsightCounts;aspects:InsightAspect[];metrics:InsightMetric[];evidence:InsightEvidence[];limitations:string[];message:string;recentActivity?:InsightRecentActivity|null;parentAspects?:InsightParentAspect[]};
export type InsightQuestion = "SUMMARY"|"CAUSES"|"IMPROVEMENTS"|"REVIEW_ACTIVITY"|"CUSTOM";
export type InsightChatStatus = {available:boolean;activityAvailable?:boolean;state:string;message:string;questions:{id:Exclude<InsightQuestion,"CUSTOM">;text:string}[];accessPolicy:string;maxCustomTextLength:number};
export type InsightPoint = {text:string;evidenceIds:string[];metricIds:string[]};
export type InsightSource = {source:string;state:string;from:string;to:string;observedAt:string|null;population:string;metricIds:string[];note:string};
export type InsightContextRequest = {appId:number;days:number;snapshotId:string;contextDigest:string;questionId:InsightQuestion;text?:string};
export type InsightPrepared = {appId:number;days:number;snapshotId:string;contextDigest:string;answerContextDigest:string;
 questionId:InsightQuestion;questionText:string;retrievalPolicy:string;retrievalMode:string;answerable:boolean;
 metrics:InsightMetric[];evidence:InsightEvidence[];sources:InsightSource[];limitations:string[]};
export type InsightRequest = InsightContextRequest & {requestId:string;answerContextDigest:string};
export type InsightAnswer = {requestId:string;questionId:InsightQuestion;replayed:boolean;basis:string;appId:number;days:number;snapshotId:string;contextDigest:string;
 answerContextDigest:string;retrievalPolicy:string;retrievalMode:string;sources:InsightSource[];
 summary:string;observations:InsightPoint[];interpretations:InsightPoint[];causeCandidates:InsightPoint[];recommendations:InsightPoint[];limitations:string[];evidence:InsightEvidence[];metrics:InsightMetric[]};

const states = new Set(["READY","NO_DATA","NOT_ANALYZED","NOT_CONFIGURED","PENDING_CONTRACT","PERMISSION_UNCONFIRMED","SNAPSHOT_INVALID","SOURCE_UNAVAILABLE"]);
const parentIds = new Set(["BALANCE","CHARACTER","CONTENT","GAMEPLAY","GRAPHICS","MONETIZATION","OPERATIONS","SOCIAL","SOUND","STORY","TECHNICAL","USABILITY"]);
export const uuid = (v:unknown):v is string => typeof v==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(v);
const text = (v:unknown,max=4000):v is string => typeof v==="string"&&Array.from(v).length<=max;
const nonempty = (v:unknown,max=4000):v is string => text(v,max)&&Boolean(v.trim());
const integer = (v:unknown):v is number => typeof v==="number"&&Number.isSafeInteger(v)&&v>=0;
const hash = (v:unknown):v is string => typeof v==="string"&&/^[0-9a-f]{64}$/.test(v);
const date = (v:unknown):v is string => typeof v==="string"&&Number.isFinite(Date.parse(v));
const strings = (v:unknown,max=32):v is string[] => Array.isArray(v)&&v.length<=max&&v.every(x=>text(x));
const unique = (v:{id:string}[]) => new Set(v.map(x=>x.id)).size===v.length;
function invalid():never {throw new ApiError(0,"INVALID_RESPONSE");}
const genre = (v:InsightGenre) => v&&nonempty(v.id,100)&&nonempty(v.name,200);
const evidence = (v:InsightEvidence) => v&&nonempty(v.id,160)&&nonempty(v.reviewId,100)&&nonempty(v.quote,800)&&integer(v.start)&&integer(v.end)&&v.end>v.start&&v.end-v.start===Array.from(v.quote).length&&hash(v.textSha256)&&date(v.createdAt)&&strings(v.labels,146)&&text(v.sourceUrl,2000);
const metric = (v:InsightMetric) => v&&nonempty(v.id,160)&&text(v.label,300)&&integer(v.value)&&integer(v.denominator)&&text(v.unit,40);
const sameFields = (a:object,b:object,fields:string[]) => fields.every(k=>(a as Record<string,unknown>)[k]===(b as Record<string,unknown>)[k]);
const sameEvidence = (a:InsightEvidence,b:InsightEvidence) => sameFields(a,b,["id","reviewId","quote","start","end","textSha256","createdAt","sourceUrl"])&&JSON.stringify(a.labels)===JSON.stringify(b.labels);
const sameMetric = (a:InsightMetric,b:InsightMetric) => sameFields(a,b,["id","label","value","unit","denominator"]);
const sameSource = (a:InsightSource,b:InsightSource) => sameFields(a,b,["source","state","from","to","observedAt","population","note"])&&JSON.stringify(a.metricIds)===JSON.stringify(b.metricIds);
const activityWindow = (v:InsightActivityWindow|null|undefined):v is InsightActivityWindow => Boolean(v&&date(v.from)&&date(v.to)&&Date.parse(v.from)<Date.parse(v.to));
const nullableCount = (v:unknown) => v===null||integer(v);
const sameInstant = (a:string,b:string) => Date.parse(a)===Date.parse(b);
export function validRecentActivity(activity:InsightRecentActivity|null|undefined,view:ReviewInsightView){
 if(activity===undefined||activity===null)return true;
 if(!["PARTIAL","COMPLETE_FOR_QUERY","UNAVAILABLE"].includes(activity.state)||activity.timeBasis!=="REVIEW_CREATED_AT"||activity.timezone!=="Asia/Seoul"
  ||!Array.isArray(activity.periods)||!Array.isArray(activity.daily)||!strings(activity.limitations))return false;
 if(activity.state==="UNAVAILABLE")return activity.asOf===null&&activity.availableWindow===null&&activity.periods.length===0&&activity.daily.length===0;
 if(!date(activity.asOf)||!activityWindow(activity.availableWindow)||!view.window||!activityWindow(view.window)||!view.counts||!integer(view.counts.collected)||!sameInstant(activity.asOf,view.window.to)
  ||!sameInstant(activity.availableWindow.to,activity.asOf)||Date.parse(activity.availableWindow.from)>Date.parse(view.window.from)
  ||activity.periods.length!==2||new Set(activity.periods.map(p=>p?.days)).size!==2||activity.daily.length>32)return false;
 const cutoff=Date.parse(activity.asOf),availableFrom=Date.parse(activity.availableWindow.from);
 for(const p of activity.periods){
  if(!p||![7,30].includes(p.days)||!activityWindow(p.currentWindow)||!activityWindow(p.previousWindow)
   ||!nullableCount(p.currentCount)||!nullableCount(p.previousCount)||typeof p.currentWindowCovered!=="boolean"||typeof p.previousWindowCovered!=="boolean"
   ||Date.parse(p.currentWindow.to)!==cutoff||Date.parse(p.currentWindow.from)!==cutoff-p.days*86400000
   ||Date.parse(p.previousWindow.to)!==Date.parse(p.currentWindow.from)||Date.parse(p.previousWindow.from)!==cutoff-2*p.days*86400000
   ||p.currentWindowCovered!==(Date.parse(p.currentWindow.from)>=availableFrom)||p.previousWindowCovered!==(Date.parse(p.previousWindow.from)>=availableFrom)
   ||p.currentCount===null||(!p.previousWindowCovered&&p.previousCount!==null)||(p.previousWindowCovered&&p.previousCount===null))return false;
  const expected=!p.currentWindowCovered?"CURRENT_WINDOW_PARTIAL":!p.previousWindowCovered?"PREVIOUS_WINDOW_UNAVAILABLE":activity.state==="PARTIAL"?"PARTIAL_SOURCE":p.previousCount===0?"ZERO_BASELINE":"READY";
  if(p.comparisonState!==expected)return false;
  if(expected==="READY"||expected==="ZERO_BASELINE"){
   if(typeof p.changeCount!=="number"||!Number.isSafeInteger(p.changeCount)||p.changeCount!==p.currentCount-p.previousCount!)return false;
   if(expected==="ZERO_BASELINE"){if(p.changePercent!==null)return false;}
   else if(typeof p.changePercent!=="number"||!Number.isFinite(p.changePercent)||Math.abs(p.changePercent-p.changeCount*100/p.previousCount!)>0.000001)return false;
  }else if(p.changeCount!==null||p.changePercent!==null)return false;
 }
 const current=activity.periods.find(p=>p.days===view.days);
 if(!current||current.currentCount!==view.counts.collected)return false;
 let prior=Date.parse(view.window.from),count=0;
 for(const d of activity.daily){
  if(!d||!/^\d{4}-\d{2}-\d{2}$/.test(d.date)||!activityWindow(d.window)||!integer(d.count)||typeof d.completeDay!=="boolean")return false;
  const start=Date.parse(d.date+"T00:00:00+09:00"),end=start+86400000;
  if(!Number.isFinite(start)||new Date(start+9*3600000).toISOString().slice(0,10)!==d.date
   ||Date.parse(d.window.from)!==Math.max(start,Date.parse(view.window.from))||Date.parse(d.window.to)!==Math.min(end,cutoff)
   ||Date.parse(d.window.from)!==prior||d.completeDay!==(Date.parse(d.window.from)===start&&Date.parse(d.window.to)===end))return false;
  prior=Date.parse(d.window.to);count+=d.count;
 }
 return prior===cutoff&&count===view.counts.collected;
}

export function validateInsightGames(value:InsightGameList){
 if(!value||!(states.has(value.state)||value.state==="PARTIAL")||!text(value.message)||!Array.isArray(value.games)||value.games.length>20000||!Array.isArray(value.genres)||!value.genres.every(genre))return invalid();
 if(!value.games.every(g=>g&&integer(g.appId)&&g.appId>0&&text(g.name,400)&&Array.isArray(g.genres)&&g.genres.every(genre)&&uuid(g.snapshotId)&&date(g.asOf)&&integer(g.reviewCount)&&text(g.qualityStatus,80))||new Set(value.games.map(g=>g.appId)).size!==value.games.length)return invalid();
 return value;
}
function validParentAspects(value:ReviewInsightView){
 const parents=value.parentAspects;
 if(parents===undefined)return true;
 if(!Array.isArray(parents)||parents.length>12||!parents.every(p=>p&&parentIds.has(p.parentId)&&nonempty(p.label,200)
  &&[p.positiveOnly,p.negativeOnly,p.mixed,p.uniqueReviews].every(integer)
  &&p.uniqueReviews===p.positiveOnly+p.negativeOnly+p.mixed&&p.uniqueReviews<=value.counts.labeled)
  ||new Set(parents.map(p=>p.parentId)).size!==parents.length)return false;
 // The server owns per-review union counts. Child aggregates provide bounds,
 // never a substitute sum from which this client fabricates parent predictions.
 if(value.aspects.some(a=>a.uniqueReviews>0&&!parents.some(p=>p.parentId===a.leafId.split(".")[0])))return false;
 return parents.every(parent=>{
  const children=value.aspects.filter(a=>a.leafId.split(".")[0]===parent.parentId);
  const positive=parent.positiveOnly+parent.mixed,negative=parent.negativeOnly+parent.mixed;
  if(!children.length)return parent.uniqueReviews===0;
  return parent.uniqueReviews>=Math.max(...children.map(a=>a.uniqueReviews))
   &&parent.uniqueReviews<=children.reduce((sum,a)=>sum+a.uniqueReviews,0)
   &&positive>=Math.max(...children.map(a=>a.positiveOnly+a.mixed))
   &&positive<=children.reduce((sum,a)=>sum+a.positiveOnly+a.mixed,0)
   &&negative>=Math.max(...children.map(a=>a.negativeOnly+a.mixed))
   &&negative<=children.reduce((sum,a)=>sum+a.negativeOnly+a.mixed,0)
   &&parent.mixed>=Math.max(...children.map(a=>a.mixed));
 });
}
export function validateInsightView(value:ReviewInsightView,appId:number,days:number,snapshotId?:string){
 if(!value||!states.has(value.state)||value.appId!==appId||value.days!==days||!(value.gameName===null||text(value.gameName))||!text(value.message)||!Array.isArray(value.genres)||!value.genres.every(genre)||!strings(value.limitations)||!Array.isArray(value.aspects)||!Array.isArray(value.metrics)||!Array.isArray(value.evidence))return invalid();
 if(!validRecentActivity(value.recentActivity,value))return invalid();
 const scopedEmpty=value.state==="NO_DATA"&&value.recentActivity&&value.recentActivity.state!=="UNAVAILABLE";
 if(value.state!=="READY"&&value.state!=="NOT_ANALYZED"&&!scopedEmpty)return value;
 if(!text(value.gameName)||!uuid(value.snapshotId)||!hash(value.contextDigest)||(snapshotId&&value.snapshotId!==snapshotId)||!date(value.asOf)||!value.window||!date(value.window.from)||!date(value.window.to)||Date.parse(value.window.from)>=Date.parse(value.window.to)||!text(value.qualityStatus,80)||!text(value.modelVersion,256)||!text(value.taxonomyVersion,80))return invalid();
 const c=value.counts;
 if(!c||![c.collected,c.analyzed,c.labeled,c.noAspectPredicted,c.failed,c.abstained].every(integer)||c.analyzed!==c.labeled+c.noAspectPredicted||c.collected!==c.analyzed+c.failed+c.abstained||scopedEmpty&&c.collected!==0)return invalid();
 if(value.aspects.length>73||!value.aspects.every(a=>a&&text(a.leafId,160)&&text(a.label,300)&&text(a.category,300)&&[a.positiveOnly,a.negativeOnly,a.mixed,a.uniqueReviews].every(integer)&&a.uniqueReviews===a.positiveOnly+a.negativeOnly+a.mixed&&a.uniqueReviews<=c.analyzed)||new Set(value.aspects.map(a=>a.leafId)).size!==value.aspects.length)return invalid();
 if(!validParentAspects(value))return invalid();
 if(value.evidence.length>6||!value.evidence.every(evidence)||!unique(value.evidence)||value.metrics.length>300||!value.metrics.every(metric)||!unique(value.metrics))return invalid();
 return value;
}

function validSources(sources:InsightSource[],metrics:InsightMetric[],window?:ReviewInsightView["window"]){
 if(!Array.isArray(sources)||!sources.length||sources.length>16||new Set(sources.map(s=>s?.source)).size!==sources.length)return false;
 const ids=new Set(metrics.map(m=>m.id));
 return sources.every(s=>s&&nonempty(s.source,160)&&nonempty(s.state,80)&&date(s.from)&&date(s.to)&&Date.parse(s.from)<Date.parse(s.to)
  &&(!window||s.from===window.from&&s.to===window.to)&&(s.observedAt===null||date(s.observedAt))&&text(s.population,4000)&&text(s.note,4000)
  &&strings(s.metricIds,64)&&new Set(s.metricIds).size===s.metricIds.length&&s.metricIds.every(id=>ids.has(id)))
  &&metrics.every(m=>sources.some(s=>s.metricIds.includes(m.id)));
}
export function validateInsightPrepared(value:InsightPrepared,request:InsightContextRequest,view:ReviewInsightView){
 if(!value||!sameFields(value,request,["appId","days","snapshotId","contextDigest","questionId"])||value.appId!==view.appId||value.days!==view.days||value.snapshotId!==view.snapshotId||value.contextDigest!==view.contextDigest
  ||!hash(value.answerContextDigest)||!nonempty(value.questionText,400)||(request.questionId==="CUSTOM"&&value.questionText!==request.text)
  ||!nonempty(value.retrievalPolicy,160)||!nonempty(value.retrievalMode,160)||typeof value.answerable!=="boolean"||!strings(value.limitations))return invalid();
 if(!Array.isArray(value.evidence)||value.evidence.length>6||!value.evidence.every(evidence)||!unique(value.evidence)
  ||!Array.isArray(value.metrics)||value.metrics.length>64||!value.metrics.every(m=>metric(m)&&!m.id.startsWith("aspect."))||!unique(value.metrics)||!validSources(value.sources,value.metrics,view.window))return invalid();
 const publication=value.metrics.find(m=>m.id==="reviews.published.currentWindow"),activity=view.recentActivity;
 const observedActivity=["REVIEW_ACTIVITY","CUSTOM"].includes(value.questionId)&&value.retrievalMode==="OBSERVED_REVIEW_ACTIVITY_METRICS"
  &&activity&&activity.state!=="UNAVAILABLE"&&value.evidence.length===0&&value.metrics.length===1&&publication
  &&publication.value===view.counts.collected&&publication.denominator===view.counts.collected
  &&value.sources.length===1&&value.sources[0].source==="STEAM_REVIEW_PUBLICATION"&&value.sources[0].state===activity.state
  &&value.sources[0].observedAt===null&&value.sources[0].population==="SNAPSHOT_SCOPED_DISTINCT_REVIEW_PUBLICATIONS_BY_CREATED_AT"
  &&value.sources[0].metricIds.length===1&&value.sources[0].metricIds[0]===publication.id;
 if(value.answerable!==Boolean(value.evidence.length>0||observedActivity))return invalid();
 return value;
}
// Paid responses must match this question's prepared sources, not the View's
// default excerpts. Generated prose cannot replace observations or citations.
export function validateInsightAnswer(value:InsightAnswer,request:InsightRequest,prepared:InsightPrepared){
 if(!value||!sameFields(value,request,["requestId","questionId","appId","days","snapshotId","contextDigest","answerContextDigest"])||!sameFields(value,prepared,["appId","days","snapshotId","contextDigest","answerContextDigest","questionId","retrievalPolicy","retrievalMode"])
  ||value.basis!=="GAME_REVIEW_SNAPSHOT"||typeof value.replayed!=="boolean"||!text(value.summary,6000)||!strings(value.limitations))return invalid();
 if(!Array.isArray(value.evidence)||value.evidence.length!==prepared.evidence.length||!value.evidence.every(evidence)||!unique(value.evidence)
  ||!Array.isArray(value.metrics)||value.metrics.length!==prepared.metrics.length||!value.metrics.every(metric)||!unique(value.metrics)||!validSources(value.sources,value.metrics)||value.sources.length!==prepared.sources.length)return invalid();
 if(value.evidence.some(e=>!prepared.evidence.some(source=>sameEvidence(e,source)))||value.metrics.some(m=>!prepared.metrics.some(source=>sameMetric(m,source)))||value.sources.some(s=>!prepared.sources.some(source=>sameSource(s,source))))return invalid();
 const evidenceIds=new Set(value.evidence.map(e=>e.id)),metricIds=new Set(value.metrics.map(m=>m.id));
 for(const points of [value.observations,value.interpretations,value.causeCandidates,value.recommendations])if(!Array.isArray(points)||points.length>12||!points.every(p=>p&&text(p.text,2000)&&strings(p.evidenceIds,6)&&strings(p.metricIds,64)&&p.evidenceIds.every(id=>evidenceIds.has(id))&&p.metricIds.every(id=>metricIds.has(id))))return invalid();
 return value;
}
export const reviewInsightsApi={
 async games(signal?:AbortSignal){return validateInsightGames(await serviceApi.request<InsightGameList>("/api/v1/review-insights/games",{signal}));},
 async view(appId:number,days:number,snapshotId?:string,signal?:AbortSignal){const p=new URLSearchParams({days:String(days)});if(snapshotId)p.set("snapshotId",snapshotId);return validateInsightView(await serviceApi.request<ReviewInsightView>(`/api/v1/review-insights/games/${appId}?${p}`,{signal}),appId,days,snapshotId);},
 async status(signal?:AbortSignal){const v=await serviceApi.request<InsightChatStatus>("/api/v1/review-insights/chat/status",{signal});if(!v||typeof v.available!=="boolean"||(v.activityAvailable!==undefined&&typeof v.activityAvailable!=="boolean")||!text(v.message)||!text(v.state,80)||v.accessPolicy!=="ADMIN_REVIEW_INSIGHTS"||v.maxCustomTextLength!==400||!Array.isArray(v.questions)||!v.questions.every(q=>q&&["SUMMARY","CAUSES","IMPROVEMENTS","REVIEW_ACTIVITY"].includes(q.id)&&text(q.text,400)))return invalid();return v;},
 async context(request:InsightContextRequest,view:ReviewInsightView,account:string,signal?:AbortSignal){return validateInsightPrepared(await serviceApi.request<InsightPrepared>("/api/v1/review-insights/chat/context",{method:"POST",body:request,account,signal,timeoutMs:20000}),request,view);},
 async answer(request:InsightRequest,prepared:InsightPrepared,account:string,signal?:AbortSignal){return validateInsightAnswer(await serviceApi.request<InsightAnswer>("/api/v1/review-insights/chat/answers",{method:"POST",body:request,account,signal,timeoutMs:35000}),request,prepared);}
};
