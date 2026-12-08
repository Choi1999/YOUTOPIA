import {expect,test,type Page,type Route} from "@playwright/test";

// Synthetic HTTP contracts only. No source collection, production data, API key,
// GPU or paid provider request is used by this browser suite.
const stamp="2026-11-30T01:00:00Z",profile="recent-7d-v1",run="9007199254740993";
const questions=[{id:"SUMMARY",text:"선택한 태그의 관측 규모와 분포를 설명해 주세요."},
 {id:"GROWTH",text:"같은 게임군과 대응 관측 시점의 이전 기간 비교를 설명해 주세요."},
 {id:"CONCENTRATION",text:"선택한 태그의 상위 게임 편중을 설명해 주세요."},
 {id:"BENCHMARK",text:"선택한 게임의 비교 게임군 내 위치를 설명해 주세요."}];
const admin={kind:"ADMIN",id:"11111111-1111-4111-8111-111111111111",emailVerified:false,authVersion:"1",adminGeneration:"2"};
const window={from:"2026-11-23T01:00:00Z",to:stamp,previousFrom:"2026-11-16T01:00:00Z"};
const coverage={targetGames:3,eligibleGames:2,excludedGames:1,expectedSlots:168,completeSlots:164,
 completeSlotCoverage:"0.97619047619047619048",pairedSlots:150,pairedSlotCoverage:"0.89285714285714285714"};
function metric(id:string,label:string,value:string|null,unit="명",denominator="164"){
 return {id,label,value,unit,denominator,state:value===null?"UNAVAILABLE":"AVAILABLE",reason:value===null?"INSUFFICIENT_PAIRED_SLOTS":null};
}
const metrics=[metric("ccu.meanTotal","평균 합산 CCU","1234.125"),metric("ccu.gameMedian","게임별 평균 CCU 중앙값","617.0625","명","2"),
 metric("ccu.gameQ25","게임별 평균 CCU 하위 사분위","462.796875","명","2"),metric("ccu.gameQ75","게임별 평균 CCU 상위 사분위","771.328125","명","2"),
 metric("concentration.top1Percent","상위 한 게임 비중","75","%","2"),metric("concentration.top3Percent","상위 세 게임 비중","100","%","2"),
 metric("comparison.currentMean","비교 구간 현재 평균","1200.5","명","150"),metric("comparison.previousMean","비교 구간 이전 평균","1250.75","명","150"),
 metric("comparison.changeAbsolute","비교 구간 증감","-50.25","명","150"),metric("comparison.changePercent","비교 구간 증감률","-4.0175894479","%","150"),
 metric("comparison.ascendingGamePercent","상승 게임 비율","50","%","2")];
function benchmark(appId:number,gameName:string,value:string){return {appId,gameName,alignedSlots:164,pairedSlots:150,
 metrics:[metric("game.mean","같은 관측 시점의 게임 평균 CCU",value),metric("game.sharePercent","태그 내 관측 비중",appId===570?"75":"25","%","2"),
 metric("game.cumulativePercentile","동률 포함 누적 상대 위치",appId===570?"100":"50","%","2"),
 metric("game.comparisonCurrentMean","게임 비교 현재 평균",appId===570?"900.5":"300","명","150"),metric("game.comparisonPreviousMean","게임 비교 이전 평균",appId===570?"1000.75":"250","명","150"),
 metric("game.changeAbsolute","게임 비교 증감",appId===570?"-100.25":"50","명","150"),metric("game.changePercent","게임 비교 증감률",appId===570?"-10.0174868848":"20","%","150")]};}
const benchmarks=[benchmark(570,"Synthetic Arena","925.59375"),benchmark(730,"Synthetic Workshop","308.53125")];
function view(tagId=100,appId:number|null=null,options:{zero?:boolean;missingComparison?:boolean}={}){
 const rows=metrics.map(m=>({...m}));
 if(options.zero)for(const m of rows){
  if(m.id.startsWith("ccu."))m.value="0";
  if(m.id.startsWith("concentration.")){m.value=null;m.state="UNAVAILABLE";m.reason="ZERO_DENOMINATOR";}
 }
 if(options.missingComparison)for(const m of rows)if(m.id.startsWith("comparison.")){m.value=null;m.state="UNAVAILABLE";m.reason="INSUFFICIENT_PAIRED_SLOTS";}
 const gameRows=benchmarks.map(b=>({...b,pairedSlots:options.missingComparison?0:b.pairedSlots,metrics:b.metrics.map(m=>{
  const next={...m};
  if(options.zero&&next.id==="game.mean")next.value="0";
  if(options.zero&&next.id==="game.cumulativePercentile")next.value="100";
  if(options.zero&&next.id==="game.sharePercent"){next.value=null;next.state="UNAVAILABLE";next.reason="ZERO_DENOMINATOR";}
  if(options.missingComparison&&(next.id.startsWith("game.comparison")||next.id.startsWith("game.change"))){next.value=null;next.state="UNAVAILABLE";next.reason="INSUFFICIENT_PAIRED_SLOTS";}
  return next;
 })}));
 return {state:"READY",profile,tagId,tagName:tagId===100?"합성 협동":"합성 탐험",runId:tagId===100?run:"9007199254740995",windowDays:7,slotSeconds:3600,
  window,asOf:stamp,membershipCapturedAt:stamp,population:"CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM",calculationVersion:"tag-ccu-exact-slots-v1",
  minGameCoverage:"0.8",minCompleteSlotCoverage:"0.8",coverage:options.missingComparison?{...coverage,pairedSlots:0,pairedSlotCoverage:"0"}:coverage,
  comparisonState:options.missingComparison?"INSUFFICIENT_PAIRED_SLOTS":"READY",metrics:rows,benchmarks:gameRows,
  selectedAppId:appId,selectedGame:appId===null?null:gameRows.find(x=>x.appId===appId)!,
  limitations:["합성 브라우저 검증 자료입니다. 실제 태그 전체 시장이나 고유 이용자 수가 아닙니다."],contextDigest:(tagId===100?(appId===null?"a":"c"):"b").repeat(64)};
}
type QuestionRequest={profile:string;tagId:number;runId:string;appId?:number|null;contextDigest:string;questionId:string;text?:string};
type PaidRequest=QuestionRequest&{requestId:string;answerContextDigest:string};
function prepared(request:QuestionRequest,options:{zero?:boolean;missingComparison?:boolean}={}){
 const current=view(request.tagId,request.appId??null,options),answerable=!(options.missingComparison&&request.questionId==="GROWTH");
 const selected=current.selectedGame?.metrics.map(m=>({...m,id:"selected."+m.id,label:"선택 게임 · "+m.label}))??[];
 return {profile:request.profile,tagId:request.tagId,runId:request.runId,contextDigest:request.contextDigest,questionId:request.questionId,
  appId:request.appId??null,answerContextDigest:"e".repeat(64),questionText:request.text??questions.find(q=>q.id===request.questionId)!.text,
  answerable,reason:answerable?"READY":"COMPARISON_UNAVAILABLE",metrics:[...current.metrics,...selected].sort((a,b)=>a.id.localeCompare(b.id)),coverage:current.coverage,window:current.window,
  limitations:["합성 통계 근거이며 리뷰 원문이 없어도 설명할 수 있습니다."]};
}
type Prepared=ReturnType<typeof prepared>;
function answer(request:PaidRequest,current:Prepared){const {answerable,reason,...fields}=current;void answerable;void reason;return {...fields,requestId:request.requestId,replayed:false,basis:"TAG_MARKET_EDA_RUN",
 summary:"관측 규모와 집중도를 함께 검토한 합성 응답입니다.",observations:[{text:"관측된 합산 활동과 게임별 분포를 구분합니다.",metricIds:["ccu.meanTotal","ccu.gameMedian"]}],
 interpretations:[{text:"활동의 편중을 함께 검토해야 합니다.",metricIds:["concentration.top1Percent"]}],causeCandidates:[],
 recommendations:[{text:"관측에서 제외된 게임의 자료를 추가 확인해 보세요.",metricIds:["ccu.meanTotal"]}],limitations:current.limitations};}
type Options={admin?:boolean;notConfigured?:boolean;zero?:boolean;missingComparison?:boolean;paidAvailable?:boolean;
 tamperPrepared?:boolean;tamperAnswer?:boolean;holdContext?:Promise<void>;holdAnswer?:Promise<void>};
async function fixtures(page:Page,options:Options={}){
 const requests:{body:PaidRequest;headers:Record<string,string>}[]=[],contexts:{body:QuestionRequest;headers:Record<string,string>}[]=[],unknown:string[]=[],outside:string[]=[];
 await page.route("**/*",async route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin==="http://127.0.0.1:4199")return route.continue();
  if(url.hostname==="fonts.googleapis.com"&&request.resourceType()==="stylesheet")
   return route.fulfill({contentType:"text/css",body:"/* Synthetic local font stylesheet. */"});
  outside.push(url.origin);return route.abort();
 });
 await page.route("**/api/v1/**",async(route:Route)=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname;
  if(url.origin!=="http://127.0.0.1:4199"){outside.push(url.origin);return route.abort();}
  if(path==="/api/v1/auth/me")return options.admin===false?route.fulfill({status:401,json:{code:"AUTHENTICATION_REQUIRED"}}):route.fulfill({json:admin});
  if(path==="/api/v1/auth/csrf")return route.fulfill({json:{token:"synthetic-csrf",headerName:"X-CSRF-TOKEN"}});
  if(path==="/api/v1/auth/activity"||path==="/api/v1/events")return route.fulfill({status:204});
  if(path==="/api/v1/chat/status")return route.fulfill({json:{available:false,state:"NOT_CONFIGURED",message:"별도 소개 챗봇"}});
  if(path==="/api/v1/market-insights/scopes")return route.fulfill({json:options.notConfigured?{state:"NOT_CONFIGURED",scopes:[],message:"시장 통계 저장소가 연결되지 않았습니다."}:
   {state:"AVAILABLE",scopes:[100,200].map(tagId=>({profile,tagId,tagName:tagId===100?"합성 협동":"합성 탐험",sourceLanguage:"korean",runId:tagId===100?run:"9007199254740995",windowDays:7,asOf:stamp,state:"READY"})),message:"합성 게시 통계 범위"}});
  if(path==="/api/v1/market-insights")return route.fulfill({json:view(Number(url.searchParams.get("tagId")),url.searchParams.has("appId")?Number(url.searchParams.get("appId")):null,options)});
  if(path==="/api/v1/market-insights/chat/status")return route.fulfill({json:{available:options.paidAvailable!==false,state:options.paidAvailable===false?"NOT_CONFIGURED":"READY",message:options.paidAvailable===false?"유료 답변 미설정":"시장 통계 질문 가능",
   questions,accessPolicy:"ADMIN_MARKET_INSIGHTS",maxCustomTextLength:400}});
  if(path==="/api/v1/market-insights/chat/context"){
   const body=req.postDataJSON() as QuestionRequest;contexts.push({body,headers:req.headers()});const result=prepared(body,options);
   if(options.tamperPrepared)result.contextDigest="f".repeat(64);
   if(options.holdContext)await options.holdContext;
   try{return await route.fulfill({json:result})}catch{return;}
  }
  if(path==="/api/v1/market-insights/chat/answers"){
   const body=req.postDataJSON() as PaidRequest;requests.push({body,headers:req.headers()});const result=answer(body,prepared(body,options));
   if(options.tamperAnswer)result.metrics=result.metrics.map((m,i)=>i?m:{...m,value:"999999"});
   if(options.holdAnswer)await options.holdAnswer;
   try{return await route.fulfill({json:result})}catch{return;}
  }
  unknown.push(path);return route.fulfill({status:404,json:{code:"NOT_FOUND"}});
 });
 return {requests,contexts,unknown,outside};
}

test("synthetic market facts preserve decimal, signed values and large run IDs without paid calls",async({page},testInfo)=>{
 const calls=await fixtures(page,{admin:false});await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByRole("heading",{name:/합성 협동/}).first()).toBeVisible();
 await expect(page.getByRole("region",{name:"시장 인사이트",exact:true})).toBeVisible();
 await expect(page.getByRole("region",{name:"현재 질문 대상",exact:true})).toContainText("합성 협동 · 이번 포함 게임군 전체 · 7일 고정 관측");
 const aggregates=page.getByText("집계 자료 자세히",{exact:true}).locator("..");
 await expect(aggregates).not.toHaveAttribute("open","");
 await expect(page.getByRole("article",{name:"평균 합산 CCU",exact:true})).toBeHidden();
 await aggregates.locator("summary").first().click();
 await page.getByText("고정 실행 선택",{exact:true}).click();
 await expect(page.getByText(/달력 주간이나 현재 시각 기준의 실시간 값과 구분/)).toBeVisible();
 await expect(page.getByText(/여러 주에 걸친 상승·하락 추세를 보여주는 시계열은 아닙니다/)).toBeVisible();
 await expect(page.getByRole("textbox",{name:"고정 실행 ID",exact:true,includeHidden:true})).toHaveValue(run);
 await expect(page.getByRole("article",{name:"평균 합산 CCU",exact:true}).locator("strong")).toHaveText("1,234.13 명");
 await expect(page.getByRole("article",{name:"평균 합산 CCU",exact:true}).locator("strong")).toHaveAttribute("title","1,234.125 명");
 await expect(page.getByRole("article",{name:"비교 구간 증감",exact:true})).toContainText(/[−-]50\.25/);
 await expect(page.getByRole("region",{name:"집계 범위와 관측 충족률"}).getByText("분석 포함 게임",{exact:true})).toBeVisible();
 expect(calls.requests).toHaveLength(0);expect(calls.contexts).toHaveLength(0);expect(calls.unknown).toEqual([]);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("market-decimal-facts.png"),fullPage:true});
});

test("synthetic market chat uses metric evidence without fabricated reviews and binds the posted run",async({page})=>{
 const calls=await fixtures(page);await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByText("시장 통계 질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:questions[0].text,exact:true}).click();
 await expect(page.getByText("질문 자료 준비 완료 · 유료 답변은 아직 요청하지 않았습니다.",{exact:true})).toBeVisible();
 expect(calls.requests).toHaveLength(0);
 await page.getByRole("button",{name:"준비된 통계로 유료 답변 요청",exact:true}).click();
 await expect(page.getByText("관측 규모와 집중도를 함께 검토한 합성 응답입니다.",{exact:true})).toBeVisible();
 expect(calls.contexts).toHaveLength(1);expect(calls.requests).toHaveLength(1);
 expect(calls.contexts[0].body).toMatchObject({profile,tagId:100,runId:run,contextDigest:"a".repeat(64),questionId:"SUMMARY"});
 expect(calls.requests[0].body).toMatchObject({profile,tagId:100,runId:run,contextDigest:"a".repeat(64),answerContextDigest:"e".repeat(64),questionId:"SUMMARY"});
 expect(calls.requests[0].headers["x-csrf-token"]).toBe("synthetic-csrf");expect(calls.requests[0].headers["x-youtopia-account"]).toBe(admin.id);
 expect(calls.unknown).toEqual([]);
 await page.getByRole("textbox",{name:"선택한 태그 통계에 질문하기",exact:true}).fill("다른 합성 질문");
 await expect(page.getByRole("article",{name:"선택한 자료에 대한 답변",exact:true})).toHaveCount(0);
 await expect(page.getByRole("region",{name:"질문에 준비된 통계",exact:true})).toHaveCount(0);
 expect(calls.requests).toHaveLength(1);
});

test("synthetic benchmark preparation shows four rounded facts before paid action and preserves precise bound statistics",async({page},testInfo)=>{
 const calls=await fixtures(page);await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await page.getByRole("combobox",{name:"비교 게임",exact:true}).selectOption("570");
 await expect(page).toHaveURL(/appId=570/);
 await expect(page.getByRole("region",{name:"현재 질문 대상",exact:true})).toContainText("Synthetic Arena");
 await page.getByRole("link",{name:"질문 대상 바꾸기",exact:true}).click();
 await expect(page.getByRole("combobox",{name:"비교 게임",exact:true})).toBeFocused();
 const question=page.getByRole("button",{name:questions[3].text,exact:true});await expect(question).toBeEnabled();await question.click();
 const preparedRegion=page.getByRole("region",{name:"질문에 준비된 통계",exact:true});
 await expect(preparedRegion.getByText("질문 자료 준비 완료 · 유료 답변은 아직 요청하지 않았습니다.",{exact:true})).toBeVisible();
 const statistics=preparedRegion.getByText("질문에 사용한 통계 자세히",{exact:true}).locator("..");
 await expect(statistics).not.toHaveAttribute("open","");
 const facts=preparedRegion.getByRole("region",{name:"준비된 질문의 핵심 통계",exact:true});
 await expect(facts).toBeHidden();
 const paid=preparedRegion.getByRole("button",{name:"준비된 통계로 유료 답변 요청",exact:true});
 const paidBox=await paid.boundingBox(),detailBox=await statistics.locator("summary").first().boundingBox();
 expect(paidBox).not.toBeNull();expect(detailBox).not.toBeNull();
 expect(paidBox!.y+paidBox!.height).toBeLessThanOrEqual(detailBox!.y);
 await statistics.locator("summary").first().click();
 const expected=[
  ["선택 게임 · 같은 관측 시점의 게임 평균 CCU","925.59 명","925.59375 명"],
  ["선택 게임 · 동률 포함 누적 상대 위치","100%","100%"],
  ["선택 게임 · 태그 내 관측 비중","75%","75%"],
  ["선택 게임 · 게임 비교 증감률","−10.02%","−10.0174868848%"],
 ];
 await expect(facts.getByRole("article")).toHaveCount(4);
 for(const [index,[label,display,exact]]of expected.entries()){
  const card=facts.getByRole("article").nth(index);await expect(card).toHaveAttribute("aria-label",label);
  await expect(card.locator("strong")).toHaveText(display);await expect(card.locator("strong")).toHaveAttribute("title",exact);
 }
 const precise=preparedRegion.locator("summary").filter({hasText:"전체 통계와 정밀값 보기"}).locator("..");
 const summary=precise.locator("summary").first();
 await expect(precise).not.toHaveAttribute("open","");await expect(precise.locator("table")).toBeHidden();
 await expect(paid).toBeEnabled();
 expect(calls.contexts).toHaveLength(1);expect(calls.requests).toHaveLength(0);
 await summary.click();await expect(precise).toHaveAttribute("open","");await expect(precise.locator("table")).toBeVisible();
 for(const [label,,exact]of expected){
  const row=precise.getByRole("row").filter({has:page.getByRole("rowheader",{name:label,exact:true})});
  await expect(row.getByRole("cell").first()).toHaveText(exact);
 }
 const unroundedTotal=precise.getByRole("row").filter({has:page.getByRole("rowheader",{name:"평균 합산 CCU",exact:true})});
 await expect(unroundedTotal.getByRole("cell").first()).toHaveText("1,234.125 명");
 expect(calls.requests).toHaveLength(0);
 const scope={profile,tagId:100,runId:run,appId:570,contextDigest:"c".repeat(64),questionId:"BENCHMARK"};
 expect(calls.contexts[0].body).toMatchObject(scope);
 await expect(page.getByRole("textbox",{name:"고정 실행 ID",exact:true,includeHidden:true})).toHaveValue(run);
 expect(new URL(page.url()).searchParams.get("runId")).toBe(run);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("market-benchmark-prepared-precision.png"),fullPage:true});
 await summary.click();await statistics.locator("summary").first().click();
 await paid.click();await expect.poll(()=>calls.requests.length).toBe(1);
 const completed=page.getByRole("article",{name:"선택한 자료에 대한 답변",exact:true});
 await expect(completed).toBeFocused();
 await expect(completed.getByRole("status")).toHaveText("답변 생성 완료 · 분석 내용을 확인해 주세요.");
 await expect(completed).toContainText("합성 협동 · Synthetic Arena · 7일 고정 관측");
 await expect(statistics).not.toHaveAttribute("open","");
 expect(await completed.evaluate((element)=>Boolean(element.compareDocumentPosition(element.parentElement!.querySelector(".review-question-sources")!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
 await page.screenshot({path:testInfo.outputPath("market-answer-completed.png")});
 const reference=page.locator(".review-answer-section .review-reference a").first();
 await expect(reference).toBeVisible();
 const targetId=(await reference.getAttribute("href"))!.slice(1);
 await reference.click();
 await expect(page.locator(`[id="${targetId}"]`)).toBeFocused();
 await expect(page.locator(`[id="${targetId}"]`)).toBeVisible();
 await expect(statistics).toHaveAttribute("open","");
 await expect(precise).toHaveAttribute("open","");
 await expect(page.getByText("관측 규모와 집중도를 함께 검토한 합성 응답입니다.",{exact:true})).toBeVisible();
 expect(calls.requests[0].body).toMatchObject({...scope,answerContextDigest:"e".repeat(64)});
 expect(calls.contexts).toHaveLength(1);expect(calls.unknown).toEqual([]);expect(calls.outside).toEqual([]);
});

test("synthetic market zero and unavailable comparison remain distinct",async({page})=>{
 const calls=await fixtures(page,{zero:true,missingComparison:true});await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await page.getByText("집계 자료 자세히",{exact:true}).click();
 await expect(page.getByRole("article",{name:"평균 합산 CCU",exact:true}).locator("strong")).toHaveText("0 명");
 await expect(page.getByRole("article",{name:"비교 구간 증감률",exact:true})).toContainText(/미제공|미지원|자료 없음|계산 불가/);
 expect(calls.requests).toHaveLength(0);
});

test("synthetic market insufficient comparison prevents a paid growth answer",async({page})=>{
 const calls=await fixtures(page,{missingComparison:true});await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByText("시장 통계 질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:questions[1].text,exact:true}).click();
 await expect.poll(()=>calls.contexts.length).toBe(1);
 await expect(page.getByText(/비교.*준비되지|필요한.*계산 조건/).last()).toBeVisible();
 expect(calls.requests).toHaveLength(0);
});

test("synthetic market prepared metrics are available without a configured paid provider",async({page})=>{
 const calls=await fixtures(page,{paidAvailable:false});await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByText("유료 답변 미설정",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:questions[0].text,exact:true}).click();
 await expect.poll(()=>calls.contexts.length).toBe(1);
 await expect(page.getByText("질문 자료 준비 완료 · 유료 답변은 아직 요청하지 않았습니다.",{exact:true})).toBeVisible();
 await expect(page.getByRole("button",{name:"준비된 통계로 유료 답변 요청",exact:true})).toBeDisabled();
 expect(calls.requests).toHaveLength(0);
});

test("synthetic market altered preparation is rejected before a paid request",async({page})=>{
 const calls=await fixtures(page,{tamperPrepared:true});await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByText("시장 통계 질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:questions[0].text,exact:true}).click();
 await expect(page.getByRole("alert").last()).toContainText(/검증|확인|응답/);
 expect(calls.contexts).toHaveLength(1);expect(calls.requests).toHaveLength(0);
});

test("synthetic market altered answer metrics are rejected without automatic retries",async({page})=>{
 const calls=await fixtures(page,{tamperAnswer:true});await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByText("시장 통계 질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:questions[0].text,exact:true}).click();
 await page.getByRole("button",{name:"준비된 통계로 유료 답변 요청",exact:true}).click();
 await expect(page.getByRole("alert").last()).toContainText(/검증|확인|응답/);
 await expect(page.getByText("관측 규모와 집중도를 함께 검토한 합성 응답입니다.",{exact:true})).toHaveCount(0);
 expect(calls.requests).toHaveLength(1);
});

test("synthetic market a tag change during preparation discards the old response and skips paid calls",async({page})=>{
 let release!:()=>void;const holdContext=new Promise<void>(r=>{release=r});const calls=await fixtures(page,{holdContext});
 await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 await expect(page.getByText("시장 통계 질문 가능",{exact:true})).toBeVisible();
 await page.getByRole("button",{name:questions[0].text,exact:true}).click();
 await expect.poll(()=>calls.contexts.length).toBe(1);
 await page.getByRole("combobox",{name:/Steam 태그|시장 태그|태그 선택/}).selectOption("200");
 await expect(page.getByRole("heading",{name:/합성 탐험/}).first()).toBeVisible();release();
 await expect(page.getByText("관측 규모와 집중도를 함께 검토한 합성 응답입니다.",{exact:true})).toHaveCount(0);
 expect(calls.requests).toHaveLength(0);
});

test("synthetic market selected-game changes cannot receive a previous game's late paid answer",async({page})=>{
 let release!:()=>void;const holdAnswer=new Promise<void>(r=>{release=r});const calls=await fixtures(page,{holdAnswer});
 await page.goto("/market-insights?profile="+profile+"&tagId=100&runId="+run);
 const selected=page.getByRole("combobox",{name:/비교.*게임|선택.*게임/});
 await selected.selectOption("570");await expect(page).toHaveURL(/appId=570/);
 const ask=page.getByRole("button",{name:questions[3].text,exact:true});await expect(ask).toBeEnabled();await ask.click();
 await page.getByRole("button",{name:"준비된 통계로 유료 답변 요청",exact:true}).click();
 await expect.poll(()=>calls.requests.length).toBe(1);
 expect(calls.contexts[0].body).toMatchObject({appId:570,runId:run,contextDigest:"c".repeat(64),questionId:"BENCHMARK"});
 expect(calls.requests[0].body).toMatchObject({appId:570,runId:run,contextDigest:"c".repeat(64),questionId:"BENCHMARK"});
 await selected.selectOption("730");await expect(page).toHaveURL(/appId=730/);
 await expect(page.getByRole("region",{name:"현재 질문 대상",exact:true})).toContainText("Synthetic Workshop");
 await expect(page.getByRole("article",{name:"선택한 자료에 대한 답변",exact:true})).toHaveCount(0);release();
 await expect(page.getByText("관측 규모와 집중도를 함께 검토한 합성 응답입니다.",{exact:true})).toHaveCount(0);
 expect(calls.requests).toHaveLength(1);
});

test("synthetic market missing schema is an unavailable state rather than empty market numbers",async({page})=>{
 const calls=await fixtures(page,{notConfigured:true,admin:false});await page.goto("/market-insights");
 await expect(page.getByText("시장 통계 저장소가 연결되지 않았습니다.",{exact:true})).toBeVisible();
 await expect(page.getByRole("article",{name:"평균 합산 CCU",exact:true})).toHaveCount(0);
 expect(calls.requests).toHaveLength(0);expect(calls.contexts).toHaveLength(0);expect(calls.unknown).toEqual([]);
});
