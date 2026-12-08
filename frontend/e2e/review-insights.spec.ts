import {expect,test,type Page,type Route} from "@playwright/test";
import type {ReviewInsightView} from "../src/service/reviewInsightsApi";

// All data below is synthetic HTTP contract data, never a real review or a
// measured NLP quality result. The browser exercises the production validators.
const stamp="2026-11-30T01:00:00Z",snapshot="12345678-1234-4234-8234-123456789abc";
const admin={kind:"ADMIN",id:"11111111-1111-4111-8111-111111111111",emailVerified:false,authVersion:"1",adminGeneration:"2"};
const quote="음악은 좋지만 반복 작업은 지루해요.";
const evidence={id:"E1",reviewId:"synthetic-review",quote,start:0,end:Array.from(quote).length,textSha256:"c".repeat(64),createdAt:stamp,labels:["SOUND.MUSIC_BGM::긍정"],sourceUrl:"https://steamcommunity.com/recommended/123/"};
const metric={id:"COLLECTED",label:"기간 수집 리뷰",value:5,unit:"개",denominator:5};
const freshQuote="메뉴가 복잡해서 설정을 찾기 어렵습니다.";
const freshEvidence={...evidence,id:"E2",reviewId:"synthetic-unlabeled-review",quote:freshQuote,end:Array.from(freshQuote).length,labels:[]};
const factMetric={id:"steam.recommended",label:"Steam 추천 리뷰",value:2,unit:"reviews",denominator:5};
const ccuMetric={id:"steam.ccu.lastObserved",label:"마지막 CCU 관측값",value:12,unit:"명",denominator:1};
type QuestionRequest={appId:number;days:number;snapshotId:string;contextDigest:string;questionId:string;text?:string};
type PaidRequest=QuestionRequest&{requestId:string;answerContextDigest:string};
function prepared(request:QuestionRequest,options:{noMatch?:boolean;unsafe?:boolean}={}){
 const current=view(request.appId,request.days),window=current.window!;
 return {appId:request.appId,days:request.days,snapshotId:request.snapshotId,contextDigest:request.contextDigest,questionId:request.questionId,answerContextDigest:"e".repeat(64),questionText:request.text??"평가 흐름을 요약해 주세요",retrievalPolicy:"bounded-korean-lexical-v1;all-source-statuses-v1;representative-metadata-v1;literal-codepoint-clips-v1",retrievalMode:request.questionId==="CUSTOM"?"QUESTION_LEXICAL":"REPRESENTATIVE_SAMPLE",answerable:!options.noMatch,
  metrics:[factMetric,ccuMetric],evidence:options.noMatch?[]:[options.unsafe?{...freshEvidence,sourceUrl:"javascript:alert('synthetic')"}:freshEvidence],
  sources:[{source:"STEAM_REVIEWS",state:"READY",from:window.from,to:window.to,observedAt:stamp,population:"SYNTHETIC_SCOPED_UNIQUE_REVIEWS",metricIds:[factMetric.id],note:"합성 리뷰 메타데이터: 모델 감성 예측과 구분합니다."},
   {source:"STEAM_CCU",state:"READY",from:window.from,to:window.to,observedAt:stamp,population:"SYNTHETIC_CCU_OBSERVATIONS",metricIds:[ccuMetric.id],note:"합성 CCU 관측: 판매량으로 해석하지 않습니다."},
   {source:"YOUTUBE_PUBLISHED_VIDEO",state:"PENDING_CONTRACT",from:window.from,to:window.to,observedAt:null,population:"SYNTHETIC_QUERY_ASSOCIATED_VIDEOS",metricIds:[],note:"합성 영상 원천 미지원: 누락은 영이 아닙니다."}],
  limitations:["합성 질문별 원문 검색 결과입니다. 의미 검색이나 전체 원문의 완전성을 보장하지 않습니다."]};
}
type Prepared=ReturnType<typeof prepared>;
function view(appId=570,days=30):ReviewInsightView{return {state:"READY",appId,gameName:appId===570?"Synthetic Arena":"Synthetic Workshop",snapshotId:snapshot,contextDigest:(days===7?"b":"a").repeat(64),days,asOf:stamp,window:{from:"2026-11-01T01:00:00Z",to:stamp},genres:appId===570?[{id:"2",name:"전략"}]:[],language:"korean",qualityStatus:"EXPERIMENTAL",modelVersion:"d".repeat(64),taxonomyVersion:"v0.6",counts:{collected:5,analyzed:3,labeled:2,noAspectPredicted:1,failed:1,abstained:1},aspects:[{leafId:"SOUND.MUSIC_BGM",label:"음악·BGM",category:"사운드",positiveOnly:1,negativeOnly:0,mixed:1,uniqueReviews:2}],parentAspects:[{parentId:"SOUND",label:"사운드",positiveOnly:1,negativeOnly:0,mixed:1,uniqueReviews:2}],metrics:[metric],evidence:[evidence],limitations:["합성 브라우저 검증 자료입니다."],message:""};}
function answer(request:PaidRequest,current:Prepared,summary="관측된 리뷰를 요약한 합성 응답입니다."){return {...request,replayed:false,basis:"GAME_REVIEW_SNAPSHOT",summary,retrievalPolicy:current.retrievalPolicy,retrievalMode:current.retrievalMode,sources:current.sources,observations:[{text:"리뷰 원문과 추천 기록을 함께 확인합니다.",metricIds:[factMetric.id],evidenceIds:["E2"]}],interpretations:[],causeCandidates:[{text:"평가 변화의 원인은 추가 확인이 필요합니다.",metricIds:[],evidenceIds:["E2"]}],recommendations:[],limitations:["원인 후보는 확인된 인과관계가 아닙니다."],evidence:current.evidence,metrics:current.metrics};}
type Options={admin?:boolean;notConfigured?:boolean;sourceState?:"PENDING_CONTRACT"|"PERMISSION_UNCONFIRMED";legacyParent?:boolean;unsafe?:boolean;tamperAnswer?:boolean;tamperPrepared?:boolean;noMatch?:boolean;noModelLabels?:boolean;holdAnswer?:Promise<void>;holdContext?:Promise<void>};
async function fixtures(page:Page,options:Options={}){
 const requests:{body:PaidRequest;headers:Record<string,string>}[]=[],contexts:{body:QuestionRequest;headers:Record<string,string>}[]=[];
 const unknown:string[]=[];
 await page.route("**/api/v1/**",async(route:Route)=>{
  const request=route.request(),url=new URL(request.url()),path=url.pathname;
  if(path==="/api/v1/auth/me")return options.admin===false?route.fulfill({status:401,json:{code:"AUTHENTICATION_REQUIRED"}}):route.fulfill({json:admin});
  if(path==="/api/v1/auth/csrf")return route.fulfill({json:{token:"synthetic-csrf",headerName:"X-CSRF-TOKEN"}});
  if(path==="/api/v1/auth/activity"||path==="/api/v1/events")return route.fulfill({status:204});
  if(path==="/api/v1/chat/status")return route.fulfill({json:{available:false,state:"NOT_CONFIGURED",message:"별도 소개 챗봇"}});
  if(path==="/api/v1/review-insights/games"&&options.sourceState)return route.fulfill({json:{state:options.sourceState,games:[],genres:[],message:"합성 자료 조회 상태"}});
  if(path==="/api/v1/review-insights/games")return route.fulfill({json:options.notConfigured?{state:"NOT_CONFIGURED",games:[],genres:[],message:"분석 저장소가 연결되지 않았습니다."}:{state:"READY",games:[{appId:570,name:"Synthetic Arena",genres:[{id:"2",name:"전략"}],snapshotId:snapshot,asOf:stamp,reviewCount:5,qualityStatus:"EXPERIMENTAL"},{appId:10,name:"Synthetic Workshop",genres:[],snapshotId:snapshot,asOf:stamp,reviewCount:2,qualityStatus:"EXPERIMENTAL"}],genres:[{id:"2",name:"전략"}],message:"합성 공개 자료 목록"}});
  if(/^\/api\/v1\/review-insights\/games\/\d+$/.test(path)){
   const current=view(Number(path.split("/").pop()),Number(url.searchParams.get("days")));
   if(options.legacyParent)delete current.parentAspects;
   if(options.unsafe)current.evidence=[{...evidence,sourceUrl:"javascript:alert('synthetic')"}];
   if(options.noModelLabels){current.counts={...current.counts,labeled:0,noAspectPredicted:3};current.aspects=[];current.parentAspects=[];current.evidence=[];}
   return route.fulfill({json:options.notConfigured?{...current,state:"NOT_CONFIGURED",message:"분석 저장소가 연결되지 않았습니다."}:current});
  }
  if(path==="/api/v1/review-insights/chat/status")return route.fulfill({json:{available:true,state:"READY",message:"질문 가능",questions:[{id:"SUMMARY",text:"평가 흐름을 요약해 주세요"},{id:"CAUSES",text:"원인 후보와 한계를 설명해 주세요"},{id:"IMPROVEMENTS",text:"검토할 개선 방향을 제안해 주세요"}],accessPolicy:"ADMIN_REVIEW_INSIGHTS",maxCustomTextLength:400}});
  if(path==="/api/v1/review-insights/chat/context"){
   const body=request.postDataJSON() as QuestionRequest;contexts.push({body,headers:request.headers()});
   const result=prepared(body,options);if(options.tamperPrepared)result.contextDigest="f".repeat(64);
   if(options.holdContext)await options.holdContext;
   try{return await route.fulfill({json:result})}catch{return;}
  }
  if(path==="/api/v1/review-insights/chat/answers"){
   const body=request.postDataJSON() as PaidRequest;requests.push({body,headers:request.headers()});
   const result=answer(body,prepared(body,options),options.unsafe?"<img src=x onerror=alert('synthetic')>":"관측된 리뷰를 요약한 합성 응답입니다.");
   if(options.tamperAnswer)result.evidence=[{...freshEvidence,quote:"변조된 원문 발췌",end:Array.from("변조된 원문 발췌").length}];
   if(options.holdAnswer)await options.holdAnswer;
   try{return await route.fulfill({json:result})}catch{/* Context switches can abort the HTTP request. */return;}
  }
  unknown.push(path);return route.fulfill({status:404,json:{code:"NOT_FOUND"}});
 });
 return {requests,contexts,unknown};
}

test("synthetic HTTP: official genres, real contract counts and account-bound contextual questions",async({page},testInfo)=>{
 const calls=await fixtures(page);
 await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"})).toBeVisible();
 const workspace=page.getByRole("region",{name:"리뷰 인사이트 작업 영역",exact:true});
 await expect(workspace.getByRole("combobox",{name:"리뷰 분석 게임",exact:true})).toHaveCount(1);
 await expect(workspace.getByRole("combobox",{name:"리뷰 분석 기간",exact:true})).toHaveCount(1);
 await expect(page.getByLabel("현재 질문 대상",{exact:true})).toContainText("Synthetic Arena · 최근 30일");
 const analysis=page.getByText("분석 자료 자세히",{exact:true}).locator("..");
 await expect(analysis).not.toHaveAttribute("open","");
 await expect(page.getByRole("table")).toBeHidden();
 await analysis.locator("summary").first().click();
 await expect(page.getByText("실험 모델 예측 · 품질 검토 중")).toBeVisible();
 await expect(page.getByLabel("평가 집계 수준")).toHaveValue("parent");
 await expect(page.getByRole("table")).toHaveAccessibleName("상위 분야의 긍정·부정·양면 예측");
 await expect(page.getByRole("table")).toContainText("사운드");
 await page.getByLabel("평가 집계 수준").selectOption("leaf");
 await expect(page.getByRole("table")).toContainText("음악·BGM");
 await expect(page.getByRole("columnheader",{name:"양면",exact:true})).toBeVisible();
 await expect(page.getByText(/분석 완료 3개 고유 리뷰 기준/)).toBeVisible();
 const limits=page.getByText("해석할 때 확인할 점",{exact:true}).locator("..");
 await expect(limits).not.toHaveAttribute("open","");
 await limits.locator("summary").click();
 await expect(page.getByText(/플레이타임만으로 숙련도를 추정/)).toBeVisible();
 await analysis.locator("summary").first().click();
 await expect(page.getByRole("table")).toBeHidden();
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 const ask=page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true});
 await expect(ask).toBeEnabled();await ask.click();
 await expect(page.getByText("무료 자료 준비를 마쳤습니다. 유료 답변은 아직 요청하지 않았습니다.")).toBeVisible();
 expect(calls.contexts).toHaveLength(1);expect(calls.requests).toHaveLength(0);
 const sources=page.getByText("이 질문에 선택된 원문과 관측 자료",{exact:true}).locator("..");
 await expect(sources).not.toHaveAttribute("open","");
 await page.getByRole("button",{name:"준비된 자료로 유료 답변 요청",exact:true}).click();
 const completed=page.getByRole("region",{name:"리뷰 답변",exact:true});
 await expect(completed).toBeFocused();
 await expect(completed.getByRole("status")).toHaveText("답변이 준비됐습니다.");
 await expect(completed).toContainText("질문 대상: Synthetic Arena · 최근 30일");
 await expect(completed.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toBeVisible();
 await expect(sources).not.toHaveAttribute("open","");
 expect(await completed.evaluate((element)=>Boolean(element.compareDocumentPosition(element.parentElement!.querySelector(".review-question-sources")!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
 await page.screenshot({path:testInfo.outputPath("review-answer-completed.png")});
 await expect(page.getByRole("heading",{name:"원인 후보 · 미확정 가설"})).toBeVisible();
 const originalLink=page.getByRole("link",{name:"이 질문의 원문 E2",exact:true}).first();
 const originalId=(await originalLink.getAttribute("href"))!.slice(1);
 await originalLink.click();
 await expect(page.locator(`[id="${originalId}"]`)).toBeFocused();
 await expect(sources).toHaveAttribute("open","");
 await expect(page.locator(`[id="${originalId}"]`)).toBeVisible();
 const metricLink=page.locator("a.review-reference").filter({hasText:"Steam 추천 리뷰:"}).first();
 const metricId=(await metricLink.getAttribute("href"))!.slice(1);
 await metricLink.click();
 await expect(page.locator(`[id="${metricId}"]`)).toBeFocused();
 await expect(page.locator(`[id="${metricId}"]`)).toBeVisible();
 await expect(page.getByText(freshQuote,{exact:true})).toBeVisible();
 await expect(page.locator(".review-reference").filter({hasText:"Steam 추천 리뷰:"})).toHaveText(/Steam 추천 리뷰: 2개.*(?:분모 5|기준 수집 리뷰 5개)/);
 await expect(page.getByText("합성 영상 원천 미지원: 누락은 영이 아닙니다.")).toBeVisible();
 await expect(page.getByText("합성 CCU 관측: 판매량으로 해석하지 않습니다.")).toBeVisible();
 const videoSource=page.getByRole("article",{name:"YOUTUBE_PUBLISHED_VIDEO 원천 상태"});
 await expect(videoSource).toContainText("PENDING_CONTRACT");
 await expect(videoSource).toContainText("SYNTHETIC_QUERY_ASSOCIATED_VIDEOS");
 await expect(videoSource).toContainText("범위");
 await expect(videoSource).toContainText("자료 미지원·누락을 영으로 표시하지 않습니다.");
 await expect(videoSource.locator("dd")).toHaveCount(0);
 expect(calls.contexts).toHaveLength(1);expect(calls.contexts[0].headers["x-csrf-token"]).toBe("synthetic-csrf");
 expect(calls.contexts[0].headers["x-youtopia-account"]).toBe(admin.id);
 expect(calls.contexts[0].body).toEqual({appId:570,days:30,snapshotId:snapshot,contextDigest:"a".repeat(64),questionId:"SUMMARY"});
 expect(calls.requests).toHaveLength(1);expect(calls.requests[0].headers["x-csrf-token"]).toBe("synthetic-csrf");
 expect(calls.requests[0].headers["x-youtopia-account"]).toBe(admin.id);
 expect(calls.requests[0].body).toEqual({requestId:expect.stringMatching(/^[a-f0-9-]{36}$/),appId:570,days:30,snapshotId:snapshot,contextDigest:"a".repeat(64),answerContextDigest:"e".repeat(64),questionId:"SUMMARY"});
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("review-insights-v2-prepared-answer.png"),fullPage:true});
 await page.getByRole("combobox",{name:"공식 장르",exact:true}).selectOption("UNKNOWN");
 await expect(page.getByRole("combobox",{name:"리뷰 분석 게임"}).getByRole("option",{name:"Synthetic Arena",exact:true})).toHaveCount(0);
 await page.getByRole("combobox",{name:"리뷰 분석 게임"}).selectOption("10");
 await page.getByRole("combobox",{name:"리뷰 분석 기간"}).selectOption("7");
 await expect(page.getByRole("heading",{name:"Synthetic Workshop · 최근 7일 리뷰 분석"})).toBeVisible();
 await expect(page.getByLabel("현재 질문 대상",{exact:true})).toContainText("Synthetic Workshop · 최근 7일");
 await expect(page.getByRole("region",{name:"리뷰 답변",exact:true})).toHaveCount(0);
 await expect(page).toHaveURL(/genre=UNKNOWN/);await expect(page).toHaveURL(/days=7/);
 await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toHaveCount(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("review-insights-v2.png"),fullPage:true});
 expect(calls.unknown).toEqual([]);
});

test("synthetic review change summary leads with opposing periods and links to its source",async({page},testInfo)=>{
 const calls=await fixtures(page,{admin:false});
 await page.route("**/api/v1/review-insights/games/570?**",async route=>{
  const day=86400000,cutoff=Date.parse(stamp),from=cutoff-30*day,iso=(n:number)=>new Date(n).toISOString();
  const current=view(570,30);
  current.window={from:iso(from),to:stamp};
  current.counts={collected:19,analyzed:19,labeled:2,noAspectPredicted:17,failed:0,abstained:0};
  current.metrics=[{...metric,value:19,denominator:19}];
  const daily=[];
  for(let start=from;start<cutoff;){
   const date=new Date(start+9*3600000).toISOString().slice(0,10),midnight=Date.parse(date+"T00:00:00+09:00"),end=Math.min(midnight+day,cutoff);
   const count=[[cutoff-day,2],[cutoff-10*day,13],[cutoff-20*day,4]].filter(([at])=>at>=start&&at<end).reduce((sum,[,n])=>sum+n,0);
   daily.push({date,window:{from:iso(start),to:iso(end)},count,completeDay:start===midnight&&end===midnight+day});start=end;
  }
  current.recentActivity={state:"COMPLETE_FOR_QUERY",timeBasis:"REVIEW_CREATED_AT",timezone:"Asia/Seoul",asOf:stamp,
   availableWindow:{from:iso(cutoff-60*day),to:stamp},daily,limitations:[],periods:([7,30]as const).map(days=>{
    const now=days===7?2:19,previous=days===7?13:7;
    return {days,currentWindow:{from:iso(cutoff-days*day),to:stamp},previousWindow:{from:iso(cutoff-2*days*day),to:iso(cutoff-days*day)},currentCount:now,previousCount:previous,currentWindowCovered:true,previousWindowCovered:true,comparisonState:"READY",changeCount:now-previous,changePercent:(now-previous)*100/previous};
   })};
  await route.fulfill({json:current});
 });
 await page.goto("/review-insights?appId=570&days=30");
 const summary=page.getByRole("region",{name:"리뷰 작성량 변화 요약"});
 await expect(summary).toContainText("증감 방향이 다릅니다");
 await expect(summary.getByRole("article",{name:"7일 변화 요약"})).toContainText("11건 줄었습니다");
 await expect(summary.getByRole("article",{name:"30일 변화 요약"})).toContainText("12건 늘었습니다");
 await page.getByRole("link",{name:"최근 작성 현황·수집 범위 확인"}).click();
 await expect(page.locator("#review-recent-activity")).toBeFocused();
 await expect(page.locator("#review-recent-activity")).toBeVisible();
 await expect(page.getByText("분석 자료 자세히",{exact:true}).locator("..")).toHaveAttribute("open","");
 await page.getByRole("link",{name:"원문 발췌 확인"}).click();
 await expect(page.locator("#review-source-excerpts")).toBeFocused();
 expect(calls.requests).toHaveLength(0);
 await summary.scrollIntoViewIfNeeded();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("review-change-summary-synthetic.png"),fullPage:true});
});

test("synthetic HTTP: late responses cannot survive a game or period change",async({page})=>{
 let release!:()=>void;const holdAnswer=new Promise<void>(r=>{release=r});
 const calls=await fixtures(page,{holdAnswer});
 await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await page.getByRole("button",{name:"준비된 자료로 유료 답변 요청",exact:true}).click();
 await expect.poll(()=>calls.requests.length).toBe(1);
 await page.getByRole("combobox",{name:"리뷰 분석 기간"}).selectOption("7");
 await expect(page.getByRole("heading",{name:"Synthetic Arena · 최근 7일 리뷰 분석"})).toBeVisible();
 await page.getByRole("combobox",{name:"리뷰 분석 게임"}).selectOption("10");
 await expect(page.getByRole("heading",{name:"Synthetic Workshop · 최근 7일 리뷰 분석"})).toBeVisible();
 release();await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toHaveCount(0);
 expect(calls.requests).toHaveLength(1);
});

test("synthetic HTTP: missing configuration and anonymous access expose no invented results",async({page})=>{
 const calls=await fixtures(page,{notConfigured:true,admin:false});
 await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByRole("heading",{name:"리뷰 분석 자료가 아직 연결되지 않았습니다."}).first()).toBeVisible();
 await expect(page.getByText("리뷰 분석 데이터 없음. 자료가 준비되면 현재 화면에서 다시 확인할 수 있습니다.")).toBeVisible();
 await expect(page.getByRole("table")).toHaveCount(0);
 await expect(page.getByRole("button",{name:"질문 자료 무료 준비"})).toHaveCount(0);
 expect(calls.requests).toHaveLength(0);
});

test("synthetic HTTP: unsafe prose stays text and source links are restricted",async({page})=>{
 let dialogs=0;page.on("dialog",async d=>{++dialogs;await d.dismiss()});
 await fixtures(page,{unsafe:true});await page.goto("/review-insights?appId=570&days=30");
 await page.getByText("분석 자료 자세히",{exact:true}).click();
 await expect(page.getByText("원문 링크 미제공").first()).toBeVisible();
 await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0);
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await page.getByRole("button",{name:"준비된 자료로 유료 답변 요청",exact:true}).click();
 await expect(page.getByText("<img src=x onerror=alert('synthetic')>",{exact:true})).toBeVisible();
 await expect(page.locator(".review-answer-summary img")).toHaveCount(0);expect(dialogs).toBe(0);
});

test("synthetic HTTP: mismatched answer context is rejected without automatic retry",async({page})=>{
 const calls=await fixtures(page,{tamperAnswer:true});await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await page.getByRole("button",{name:"준비된 자료로 유료 답변 요청",exact:true}).click();
 await expect(page.getByRole("alert")).toContainText("검증되지 않은 자료는 표시하지 않습니다");
 await expect(page.getByText(/최초 요청이 서버에 접수되지 않았다면 유료 API 호출이 시작/)).toBeVisible();
 await expect(page.getByRole("button",{name:"동일 요청으로 다시 확인"})).toBeEnabled();
 await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toHaveCount(0);
 expect(calls.requests).toHaveLength(1);
});


test("synthetic HTTP v2: no matching original evidence skips the paid endpoint",async({page})=>{
 const calls=await fixtures(page,{noMatch:true});await page.goto("/review-insights?appId=570&days=30");
 await page.getByLabel("선택한 리뷰 자료에 질문하기").fill("합성 무일치 질문");
 await page.getByRole("button",{name:"질문 자료 무료 준비",exact:true}).click();
 await expect.poll(()=>calls.contexts.length).toBe(1);
 await expect(page.getByText(/관련 원문.*없|일치.*원문.*없|찾지 못/).first()).toBeVisible();
 expect(calls.requests).toHaveLength(0);
});

test("synthetic HTTP v2: changing scope while free preparation is pending skips paid calls",async({page})=>{
 let release!:()=>void;const holdContext=new Promise<void>(r=>{release=r});
 const calls=await fixtures(page,{holdContext});await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await expect.poll(()=>calls.contexts.length).toBe(1);
 const canceled=page.waitForEvent("requestfailed",{predicate:request=>new URL(request.url()).pathname==="/api/v1/review-insights/chat/context"});
 await page.getByRole("combobox",{name:"리뷰 분석 기간"}).selectOption("7");
 await expect(page.getByRole("heading",{name:"Synthetic Arena · 최근 7일 리뷰 분석"})).toBeVisible();
 await page.getByRole("combobox",{name:"리뷰 분석 게임"}).selectOption("10");
 await expect(page.getByRole("heading",{name:"Synthetic Workshop · 최근 7일 리뷰 분석"})).toBeVisible();
 release();
 await canceled;await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toHaveCount(0);
 expect(calls.requests).toHaveLength(0);
});

test("synthetic HTTP v2: altered prepared context is rejected before any paid request",async({page})=>{
 const calls=await fixtures(page,{tamperPrepared:true});await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await expect(page.getByRole("alert")).toContainText("검증되지 않은 자료는 표시하지 않습니다");
 expect(calls.contexts).toHaveLength(1);expect(calls.requests).toHaveLength(0);
});

test("synthetic HTTP v2: source reviews remain searchable when the classifier predicts no aspect",async({page})=>{
 const calls=await fixtures(page,{noModelLabels:true});await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByText("질문 가능",{exact:true})).toBeVisible();
 await page.getByLabel("선택한 리뷰 자료에 질문하기").fill("메뉴 설정은 어떤가요?");
 await page.getByRole("button",{name:"질문 자료 무료 준비",exact:true}).click();
 await page.getByText("이 질문에 선택된 원문과 관측 자료",{exact:true}).click();
 await expect(page.getByText(freshQuote,{exact:true})).toBeVisible();
 expect(calls.requests).toHaveLength(0);
 await page.getByRole("button",{name:"준비된 자료로 유료 답변 요청",exact:true}).click();
 await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toBeVisible();
 expect(calls.contexts).toHaveLength(1);expect(calls.requests).toHaveLength(1);
 expect(calls.contexts[0].body.questionId).toBe("CUSTOM");
 expect(calls.requests[0].body.text).toBe("메뉴 설정은 어떤가요?");
});

for(const state of ["PENDING_CONTRACT","PERMISSION_UNCONFIRMED"] as const){
 test(`synthetic HTTP: ${state} remains an explicit source state`,async({page})=>{
  const calls=await fixtures(page,{sourceState:state});await page.goto("/review-insights?appId=570&days=30");
  const message=state==="PENDING_CONTRACT"?"리뷰 분석 자료의 조회 연결을 준비하고 있습니다.":"리뷰 분석 자료의 조회 권한을 확인하지 못했습니다.";
  await expect(page.getByRole("heading",{name:message})).toBeVisible();
  await expect(page.getByText("서버 응답을 확인할 수 없습니다.")).toHaveCount(0);
  await expect(page.getByRole("table")).toHaveCount(0);
  expect(calls.contexts).toHaveLength(0);expect(calls.requests).toHaveLength(0);expect(calls.unknown).toEqual([]);
 });
}
test("synthetic HTTP: legacy leaf data never becomes fabricated parent aggregates",async({page})=>{
 const calls=await fixtures(page,{legacyParent:true});await page.goto("/review-insights?appId=570&days=30");
 await page.getByText("분석 자료 자세히",{exact:true}).click();
 await expect(page.getByText(/상위 집계 미제공/)).toBeVisible();
 await expect(page.getByLabel("평가 집계 수준")).toHaveValue("leaf");
 await expect(page.getByRole("option",{name:"상위 분야 · 집계 미제공"})).toHaveAttribute("disabled","");
 await expect(page.getByRole("table")).toContainText("음악·BGM");
 expect(calls.contexts).toHaveLength(0);expect(calls.requests).toHaveLength(0);expect(calls.unknown).toEqual([]);
});
