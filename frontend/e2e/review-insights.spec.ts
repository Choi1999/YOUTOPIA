import {expect,test,type Page,type Route} from "@playwright/test";
import type {InsightAnswer,InsightRequest,ReviewInsightView} from "../src/service/reviewInsightsApi";

// All data below is synthetic HTTP contract data, never a real review or a
// measured NLP quality result. The browser exercises the production validators.
const stamp="2026-11-30T01:00:00Z",snapshot="12345678-1234-4234-8234-123456789abc";
const admin={kind:"ADMIN",id:"11111111-1111-4111-8111-111111111111",emailVerified:false,authVersion:"1",adminGeneration:"2"};
const quote="음악은 좋지만 반복 작업은 지루해요.";
const evidence={id:"E1",reviewId:"synthetic-review",quote,start:0,end:Array.from(quote).length,textSha256:"c".repeat(64),createdAt:stamp,labels:["SOUND.MUSIC_BGM::긍정"],sourceUrl:"https://steamcommunity.com/recommended/123/"};
const metric={id:"COLLECTED",label:"기간 수집 리뷰",value:5,unit:"개",denominator:5};
function view(appId=570,days=30):ReviewInsightView{return {state:"READY",appId,gameName:appId===570?"Synthetic Arena":"Synthetic Workshop",snapshotId:snapshot,contextDigest:(days===7?"b":"a").repeat(64),days,asOf:stamp,window:{from:"2026-11-01T01:00:00Z",to:stamp},genres:appId===570?[{id:"2",name:"전략"}]:[],language:"korean",qualityStatus:"EXPERIMENTAL",modelVersion:"d".repeat(64),taxonomyVersion:"v0.6",counts:{collected:5,analyzed:3,labeled:2,noAspectPredicted:1,failed:1,abstained:1},aspects:[{leafId:"SOUND.MUSIC_BGM",label:"음악·BGM",category:"사운드",positiveOnly:1,negativeOnly:0,mixed:1,uniqueReviews:2}],metrics:[metric],evidence:[evidence],limitations:["합성 브라우저 검증 자료입니다."],message:""};}
function answer(request:InsightRequest,current:ReviewInsightView,summary="관측된 리뷰를 요약한 합성 응답입니다."):InsightAnswer{return {...request,replayed:false,basis:"GAME_REVIEW_SNAPSHOT",summary,observations:[{text:"음악 평가가 관측됐습니다.",metricIds:["COLLECTED"],evidenceIds:["E1"]}],interpretations:[],causeCandidates:[{text:"평가 변화의 원인은 추가 확인이 필요합니다.",metricIds:[],evidenceIds:["E1"]}],recommendations:[],limitations:["원인 후보는 확인된 인과관계가 아닙니다."],evidence:current.evidence,metrics:current.metrics};}
type Options={admin?:boolean;notConfigured?:boolean;unsafe?:boolean;tamperAnswer?:boolean;holdAnswer?:Promise<void>};
async function fixtures(page:Page,options:Options={}){
 const requests:{body:InsightRequest;headers:Record<string,string>}[]=[];
 const unknown:string[]=[];
 await page.route("**/api/v1/**",async(route:Route)=>{
  const request=route.request(),url=new URL(request.url()),path=url.pathname;
  if(path==="/api/v1/auth/me")return options.admin===false?route.fulfill({status:401,json:{code:"AUTHENTICATION_REQUIRED"}}):route.fulfill({json:admin});
  if(path==="/api/v1/auth/csrf")return route.fulfill({json:{token:"synthetic-csrf",headerName:"X-CSRF-TOKEN"}});
  if(path==="/api/v1/auth/activity"||path==="/api/v1/events")return route.fulfill({status:204});
  if(path==="/api/v1/chat/status")return route.fulfill({json:{available:false,state:"NOT_CONFIGURED",message:"별도 소개 챗봇"}});
  if(path==="/api/v1/review-insights/games")return route.fulfill({json:options.notConfigured?{state:"NOT_CONFIGURED",games:[],genres:[],message:"분석 저장소가 연결되지 않았습니다."}:{state:"READY",games:[{appId:570,name:"Synthetic Arena",genres:[{id:"2",name:"전략"}],snapshotId:snapshot,asOf:stamp,reviewCount:5,qualityStatus:"EXPERIMENTAL"},{appId:10,name:"Synthetic Workshop",genres:[],snapshotId:snapshot,asOf:stamp,reviewCount:2,qualityStatus:"EXPERIMENTAL"}],genres:[{id:"2",name:"전략"}],message:"합성 공개 자료 목록"}});
  if(/^\/api\/v1\/review-insights\/games\/\d+$/.test(path)){
   const current=view(Number(path.split("/").pop()),Number(url.searchParams.get("days")));
   if(options.unsafe)current.evidence=[{...evidence,sourceUrl:"javascript:alert('synthetic')"}];
   return route.fulfill({json:options.notConfigured?{...current,state:"NOT_CONFIGURED",message:"분석 저장소가 연결되지 않았습니다."}:current});
  }
  if(path==="/api/v1/review-insights/chat/status")return route.fulfill({json:{available:true,state:"READY",message:"질문 가능",questions:[{id:"SUMMARY",text:"평가 흐름을 요약해 주세요"},{id:"CAUSES",text:"원인 후보와 한계를 설명해 주세요"},{id:"IMPROVEMENTS",text:"검토할 개선 방향을 제안해 주세요"}],accessPolicy:"ADMIN_REVIEW_INSIGHTS",maxCustomTextLength:400}});
  if(path==="/api/v1/review-insights/chat/answers"){
   const body=request.postDataJSON() as InsightRequest;requests.push({body,headers:request.headers()});
   const current=view(body.appId,body.days);if(options.unsafe)current.evidence=[{...evidence,sourceUrl:"javascript:alert('synthetic')"}];
   const result=answer(body,current,options.unsafe?"<img src=x onerror=alert('synthetic')>":"관측된 리뷰를 요약한 합성 응답입니다.");
   if(options.tamperAnswer)result.contextDigest="f".repeat(64);
   if(options.holdAnswer)await options.holdAnswer;
   try{return await route.fulfill({json:result})}catch{/* The expected context switch can abort the HTTP request. */return;}
  }
  unknown.push(path);return route.fulfill({status:404,json:{code:"NOT_FOUND"}});
 });
 return {requests,unknown};
}

test("synthetic HTTP: official genres, real contract counts and account-bound contextual questions",async({page},testInfo)=>{
 const calls=await fixtures(page);
 await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"})).toBeVisible();
 await expect(page.getByText("실험 모델 예측 · 품질 검토 중")).toBeVisible();
 await expect(page.getByRole("table")).toContainText("음악·BGM");
 await expect(page.getByRole("columnheader",{name:"양면",exact:true})).toBeVisible();
 await expect(page.getByText(/분석 완료 3개 고유 리뷰 기준/)).toBeVisible();
 await expect(page.getByText(/플레이타임만으로 숙련도를 추정/)).toBeVisible();
 const ask=page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true});
 await expect(ask).toBeEnabled();await ask.click();
 await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toBeVisible();
 await expect(page.getByRole("heading",{name:"원인 후보 · 미확정 가설"})).toBeVisible();
 await expect(page.getByText("기간 수집 리뷰: 5개 · 분모 5")).toBeVisible();
 expect(calls.requests).toHaveLength(1);expect(calls.requests[0].headers["x-csrf-token"]).toBe("synthetic-csrf");
 expect(calls.requests[0].headers["x-youtopia-account"]).toBe(admin.id);
 expect(calls.requests[0].body).toEqual({requestId:expect.stringMatching(/^[a-f0-9-]{36}$/),appId:570,days:30,snapshotId:snapshot,contextDigest:"a".repeat(64),questionId:"SUMMARY"});
 await page.getByRole("combobox",{name:"공식 장르",exact:true}).selectOption("UNKNOWN");
 await expect(page.getByRole("combobox",{name:"리뷰 분석 게임"}).getByRole("option",{name:"Synthetic Arena",exact:true})).toHaveCount(0);
 await page.getByRole("combobox",{name:"리뷰 분석 게임"}).selectOption("10");
 await page.getByRole("combobox",{name:"리뷰 분석 기간"}).selectOption("7");
 await expect(page.getByRole("heading",{name:"Synthetic Workshop · 최근 7일 리뷰 분석"})).toBeVisible();
 await expect(page).toHaveURL(/genre=UNKNOWN/);await expect(page).toHaveURL(/days=7/);
 await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toHaveCount(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("review-insights.png"),fullPage:true});
 expect(calls.unknown).toEqual([]);
});

test("synthetic HTTP: late responses cannot survive a game or period change",async({page})=>{
 let release!:()=>void;const holdAnswer=new Promise<void>(r=>{release=r});
 const calls=await fixtures(page,{holdAnswer});
 await page.goto("/review-insights?appId=570&days=30");
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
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
 await expect(page.getByText(/공개된 리뷰 분석 게임이 없습니다/)).toBeVisible();
 await expect(page.getByRole("table")).toHaveCount(0);
 await expect(page.getByRole("button",{name:"질문 보내기"})).toHaveCount(0);
 expect(calls.requests).toHaveLength(0);
});

test("synthetic HTTP: unsafe prose stays text and source links are restricted",async({page})=>{
 let dialogs=0;page.on("dialog",async d=>{++dialogs;await d.dismiss()});
 await fixtures(page,{unsafe:true});await page.goto("/review-insights?appId=570&days=30");
 await expect(page.getByText("원문 링크 미제공")).toBeVisible();
 await expect(page.getByRole("link",{name:"Steam 원문 보기"})).toHaveCount(0);
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await expect(page.getByText("<img src=x onerror=alert('synthetic')>",{exact:true})).toBeVisible();
 await expect(page.locator(".review-answer-summary img")).toHaveCount(0);expect(dialogs).toBe(0);
});

test("synthetic HTTP: mismatched answer context is rejected without automatic retry",async({page})=>{
 const calls=await fixtures(page,{tamperAnswer:true});await page.goto("/review-insights?appId=570&days=30");
 await page.getByRole("button",{name:"평가 흐름을 요약해 주세요",exact:true}).click();
 await expect(page.getByRole("alert")).toContainText("검증되지 않은 자료는 표시하지 않습니다");
 await expect(page.getByText(/최초 요청이 서버에 접수되지 않았다면 유료 API 호출이 시작/)).toBeVisible();
 await expect(page.getByRole("button",{name:"동일 요청으로 다시 확인"})).toBeEnabled();
 await expect(page.getByText("관측된 리뷰를 요약한 합성 응답입니다.")).toHaveCount(0);
 expect(calls.requests).toHaveLength(1);
});
