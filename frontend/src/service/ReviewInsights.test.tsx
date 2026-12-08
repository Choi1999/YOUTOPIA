import {act,fireEvent,render,screen,waitFor,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {afterEach,beforeEach,expect,it,vi} from "vitest";
import {ServiceApp} from "./ServiceApp";
import {ApiError,serviceApi} from "./api";
import {reviewInsightsApi,validateInsightAnswer,validateInsightView,validateInsightGames,validateInsightPrepared,type InsightAnswer,type InsightRequest,type InsightContextRequest,type InsightPrepared,type ReviewInsightView} from "./reviewInsightsApi";

const snapshot="12345678-1234-4234-8234-123456789abc",stamp="2026-11-30T01:00:00Z";
const admin={kind:"ADMIN" as const,id:"11111111-1111-4111-8111-111111111111",emailVerified:false,authVersion:"1",adminGeneration:"2"};
const quote="음악은 좋지만 반복 작업은 지루해요.";
const evidence={id:"E1",reviewId:"synthetic-review",quote,start:0,end:Array.from(quote).length,textSha256:"c".repeat(64),createdAt:stamp,labels:["SOUND.MUSIC_BGM::긍정"],sourceUrl:"https://steamcommunity.com/recommended/123/"};
const metric={id:"COLLECTED",label:"기간 수집 리뷰",value:5,unit:"개",denominator:5};
function view(appId=570,days=30):ReviewInsightView{return {state:"READY",message:"공개 리뷰 분석",appId,gameName:appId===570?"Synthetic Arena":"Synthetic Workshop",snapshotId:snapshot,contextDigest:(days===7?"b":"a").repeat(64),days,asOf:stamp,window:{from:"2026-11-01T01:00:00Z",to:stamp},genres:[{id:"2",name:"전략"}],language:"korean",qualityStatus:"EXPERIMENTAL",modelVersion:"d".repeat(64),taxonomyVersion:"v0.6",counts:{collected:5,analyzed:3,labeled:2,noAspectPredicted:1,failed:1,abstained:1},aspects:[{leafId:"SOUND.MUSIC_BGM",label:"음악·BGM",category:"사운드",positiveOnly:1,negativeOnly:0,mixed:1,uniqueReviews:2}],metrics:[metric],evidence:[evidence],limitations:["수집된 일부 리뷰의 모델 예측입니다."]};}
const newQuote="설정 메뉴가 복잡해서 원하는 항목을 찾기 어렵습니다.";
const newEvidence={...evidence,id:"E2",reviewId:"synthetic-unlabeled",quote:newQuote,end:Array.from(newQuote).length,labels:[]};
const factMetric={id:"steam.recommended",label:"Steam 추천 리뷰",value:2,unit:"reviews",denominator:5};
function prepared(request:InsightContextRequest):InsightPrepared{return {...request,answerContextDigest:"f".repeat(64),questionText:request.text??"평가 흐름을 요약해 주세요",retrievalPolicy:"bounded-korean-lexical-v1;all-source-statuses-v1",retrievalMode:request.questionId==="CUSTOM"?"QUESTION_LEXICAL":"REPRESENTATIVE_SAMPLE",answerable:true,evidence:[newEvidence],metrics:[factMetric],sources:[{source:"REVIEW_SNAPSHOT",state:"READY",from:view().window!.from,to:stamp,observedAt:stamp,population:"SCOPED_UNIQUE_REVIEWS",metricIds:[factMetric.id],note:"기록된 추천 여부이며 항목별 감성과 구분합니다."},{source:"STEAM_CCU",state:"NOT_CONFIGURED",from:view().window!.from,to:stamp,observedAt:null,population:"CCU_OBSERVATION_POINTS_IN_SNAPSHOT_WINDOW",metricIds:[],note:"CCU 원천 미지원"}],limitations:["단어 검색과 메타데이터 표본이며 전체 의견을 대표하지 않습니다."]};}
function answer(request:InsightRequest,summary="수집된 리뷰의 관측 결과입니다."):InsightAnswer{const context=prepared(request);return {...request,replayed:false,basis:"GAME_REVIEW_SNAPSHOT",summary,retrievalPolicy:context.retrievalPolicy,retrievalMode:context.retrievalMode,sources:context.sources,observations:[{text:"기록된 원문과 추천 여부를 함께 확인합니다.",evidenceIds:["E2"],metricIds:[factMetric.id]}],interpretations:[],causeCandidates:[{text:"변화의 원인은 추가 확인이 필요합니다.",evidenceIds:["E2"],metricIds:[]}],recommendations:[],limitations:["이용자 전체 의견으로 일반화하지 않습니다."],evidence:context.evidence,metrics:context.metrics};}
async function prepareSummary(){await screen.findByText("질문 가능");const button=await screen.findByRole("button",{name:"평가 흐름을 요약해 주세요"});await waitFor(()=>expect(button).not.toBeDisabled());fireEvent.click(button);}
async function askSummary(){await prepareSummary();fireEvent.click(await screen.findByRole("button",{name:"준비된 자료로 유료 답변 요청"}));}
function go(path="/review-insights?appId=570&days=30"){window.history.replaceState({},"",path);return render(<ServiceApp/>);}
function openAnalysis(){fireEvent.click(screen.getByText("분석 자료 자세히"));}
beforeEach(()=>{
 sessionStorage.clear();vi.stubGlobal("BroadcastChannel",undefined);vi.stubEnv("VITE_PRODUCT_EVENTS_ENABLED","false");
 vi.spyOn(serviceApi,"me").mockResolvedValue(admin);
 vi.spyOn(serviceApi,"chatStatus").mockResolvedValue({available:false,state:"NOT_CONFIGURED",message:"소개 챗봇 준비 중"});
 vi.spyOn(reviewInsightsApi,"games").mockResolvedValue({state:"READY",games:[{appId:570,name:"Synthetic Arena",genres:[{id:"2",name:"전략"}],snapshotId:snapshot,asOf:stamp,reviewCount:5,qualityStatus:"EXPERIMENTAL"},{appId:10,name:"Synthetic Workshop",genres:[],snapshotId:snapshot,asOf:stamp,reviewCount:2,qualityStatus:"EXPERIMENTAL"}],genres:[{id:"2",name:"전략"}],message:"실제 공개 자료 목록"});
 vi.spyOn(reviewInsightsApi,"view").mockImplementation(async(appId,days)=>view(appId,days));
 vi.spyOn(reviewInsightsApi,"status").mockResolvedValue({available:true,state:"READY",message:"질문 가능",questions:[{id:"SUMMARY",text:"평가 흐름을 요약해 주세요"},{id:"CAUSES",text:"원인 후보와 한계를 설명해 주세요"},{id:"IMPROVEMENTS",text:"검토할 개선 방향을 제안해 주세요"}],accessPolicy:"ADMIN_REVIEW_INSIGHTS",maxCustomTextLength:400});
 vi.spyOn(reviewInsightsApi,"context").mockImplementation(async request=>prepared(request));
 vi.spyOn(reviewInsightsApi,"answer").mockImplementation(async request=>answer(request));
});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();vi.unstubAllEnvs()});

it("prepares a fixed question without a paid call even when the provider is ready",async()=>{
 go();await prepareSummary();
 expect(await screen.findByText("무료 자료 준비를 마쳤습니다. 유료 답변은 아직 요청하지 않았습니다.")).toBeVisible();
 fireEvent.click(screen.getByText("이 질문에 선택된 원문과 관측 자료"));
 expect(screen.getByText(newQuote)).toBeVisible();
 expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole("button",{name:"준비된 자료로 유료 답변 요청"}));
 expect(await screen.findByText("수집된 리뷰의 관측 결과입니다.")).toBeVisible();
 expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
 expect(vi.mocked(reviewInsightsApi.answer).mock.calls[0][0]).toMatchObject({
  ...vi.mocked(reviewInsightsApi.context).mock.calls[0][0],answerContextDigest:"f".repeat(64),
 });
});

it("keeps preparation compact and puts a visible completed answer before its collapsed sources",async()=>{
 go();await prepareSummary();
 const sources=(await screen.findByText("이 질문에 선택된 원문과 관측 자료")).closest("details")!;
 expect(sources.open).toBe(false);
 expect(screen.getByLabelText("질문 자료 요약")).toHaveTextContent("선택 원문 1건 · 연결된 관측 지표 1개");
 expect(screen.getByText(/검색 방식: REPRESENTATIVE_SAMPLE/)).not.toBeVisible();
 fireEvent.click(screen.getByText("이 질문에 선택된 원문과 관측 자료"));
 expect(sources.open).toBe(true);
 expect(screen.queryByText("답변이 준비됐습니다.")).toBeNull();
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole("button",{name:"준비된 자료로 유료 답변 요청"}));
 const result=await screen.findByRole("region",{name:"리뷰 답변"});
 const completedSources=screen.getByText("이 질문에 선택된 원문과 관측 자료").closest("details")!;
 expect(within(result).getByText("답변이 준비됐습니다.")).toBeVisible();
 expect(within(result).getByText("수집된 리뷰의 관측 결과입니다.")).toBeVisible();
 expect(result).toHaveFocus();
 expect(result.compareDocumentPosition(completedSources)&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
 expect(completedSources.open).toBe(false);
 expect(within(completedSources).getByText(newQuote)).not.toBeVisible();
 expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});

it("keeps all answer point types visible and folds unique limitations",async()=>{
 vi.mocked(reviewInsightsApi.answer).mockImplementation(async request=>({...answer(request),
  interpretations:[{text:"합성 해석입니다.",evidenceIds:["E2"],metricIds:[]}],
  recommendations:[{text:"합성 검토 제안입니다.",evidenceIds:["E2"],metricIds:[]}],
  limitations:["합성 답변의 한계입니다."," 합성 답변의 한계입니다. ","추가 확인이 필요합니다.",""]}));
 go();await askSummary();
 const result=await screen.findByRole("region",{name:"리뷰 답변"});
 for(const name of ["관측 결과","해석","원인 후보 · 미확정 가설","개선 방향 · 검토 제안"]){
  expect(within(result).getByRole("heading",{name})).toBeVisible();
 }
 const limits=within(result).getByText("답변의 한계").closest("details")!;
 expect(limits.open).toBe(false);
 expect(within(limits).getAllByRole("listitem",{hidden:true})).toHaveLength(2);
 expect(within(limits).getByText("합성 답변의 한계입니다.")).not.toBeVisible();
 fireEvent.click(within(limits).getByText("답변의 한계"));
 expect(within(limits).getByText("합성 답변의 한계입니다.")).toBeVisible();
});

it("opens the collapsed question sources when a completed answer citation is activated",async()=>{
 const user=userEvent.setup();
 go();await askSummary();
 const result=await screen.findByRole("region",{name:"리뷰 답변"});
 const sources=screen.getByText("이 질문에 선택된 원문과 관측 자료").closest("details")!;
 const links=[within(result).getAllByRole("link",{name:"이 질문의 원문 E2"})[0],
  within(result).getByRole("link",{name:/Steam 추천 리뷰: 2개/})];
 for(const link of links){
  sources.open=false;
  const target=document.getElementById(link.getAttribute("href")!.slice(1));
  expect(sources.contains(target)).toBe(true);
  link.focus();await user.keyboard("{Enter}");
  expect(sources.open).toBe(true);expect(target).toHaveFocus();
 }
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});

it("focuses a replayed completed answer once without taking focus on later renders",async()=>{
 const focus=vi.spyOn(HTMLElement.prototype,"focus");
 vi.mocked(reviewInsightsApi.answer).mockImplementation(async request=>({...answer(request),replayed:true}));
 const page=go();await askSummary();
 const result=await screen.findByRole("region",{name:"리뷰 답변"});
 expect(result).toHaveFocus();
 expect(within(result).getByText("같은 요청에 저장된 답변입니다.")).toBeVisible();
 expect(focus.mock.contexts.filter(target=>target===result)).toHaveLength(1);
 const field=screen.getByLabelText("선택한 리뷰 자료에 질문하기");field.focus();
 page.rerender(<ServiceApp/>);
 expect(field).toHaveFocus();
 expect(focus.mock.contexts.filter(target=>target===result)).toHaveLength(1);
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});

it("keeps game and period controls with the question context and discards prior answers when they change",async()=>{
 go();
 const workspace=await screen.findByRole("region",{name:"리뷰 인사이트 작업 영역"});
 await screen.findByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"});
 const games=within(workspace).getByLabelText("리뷰 분석 게임");
 const periods=within(workspace).getByLabelText("리뷰 분석 기간");
 expect(screen.getAllByLabelText("리뷰 분석 게임")).toHaveLength(1);
 expect(within(workspace).getByLabelText("현재 질문 대상")).toHaveTextContent("Synthetic Arena · 최근 30일");
 await askSummary();
 const result=await screen.findByRole("region",{name:"리뷰 답변"});
 expect(within(result).getByText("질문 대상: Synthetic Arena · 최근 30일")).toBeVisible();
 fireEvent.change(games,{target:{value:"10"}});
 await waitFor(()=>expect(screen.getByLabelText("현재 질문 대상")).toHaveTextContent("Synthetic Workshop · 최근 30일"));
 expect(screen.queryByText("수집된 리뷰의 관측 결과입니다.")).toBeNull();
 expect(window.location.search).toContain("appId=10");
 fireEvent.change(periods,{target:{value:"7"}});
 await waitFor(()=>expect(screen.getByLabelText("현재 질문 대상")).toHaveTextContent("Synthetic Workshop · 최근 7일"));
 expect(window.location.search).toContain("days=7");
 expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});

it("keeps model details folded while source links reveal the actual original evidence",async()=>{
 go();await screen.findByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"});
 const detail=screen.getByText("분석 자료 자세히").closest("details")!;
 expect(detail.open).toBe(false);
 expect(screen.getByText("기간 내 수집 리뷰")).not.toBeVisible();
 expect(screen.getByText("모델 버전")).not.toBeVisible();
 expect(screen.getByText(quote)).not.toBeVisible();
 expect(screen.getByText("실험 모델 예측 · 품질 검토 중")).toBeVisible();
 fireEvent.click(screen.getByRole("link",{name:"원문 발췌 확인"}));
 expect(detail.open).toBe(true);
 expect(screen.getByText(quote)).toBeVisible();
 expect(document.getElementById("review-source-excerpts")).toHaveFocus();
 expect(reviewInsightsApi.context).not.toHaveBeenCalled();
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});

it("discards the prepared question when the draft changes before an explicit answer request",async()=>{
 go();await screen.findByText("질문 가능");
 const field=screen.getByLabelText("선택한 리뷰 자료에 질문하기");
 fireEvent.change(field,{target:{value:"메뉴와 설정"}});
 fireEvent.click(screen.getByRole("button",{name:"질문 자료 무료 준비"}));
 fireEvent.click(await screen.findByText("이 질문에 선택된 원문과 관측 자료"));
 expect(await screen.findByText(newQuote)).toBeVisible();
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
 fireEvent.change(field,{target:{value:"음악 평가"}});
 expect(screen.queryByRole("button",{name:"준비된 자료로 유료 답변 요청"})).toBeNull();
 expect(screen.queryByText(newQuote)).toBeNull();
 fireEvent.click(screen.getByRole("button",{name:"질문 자료 무료 준비"}));
 await waitFor(()=>expect(reviewInsightsApi.context).toHaveBeenCalledTimes(2));
 expect(vi.mocked(reviewInsightsApi.context).mock.calls[1][0]).toMatchObject({questionId:"CUSTOM",text:"음악 평가"});
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});

it("replaces an earlier answer when a new fixed question is selected",async()=>{
 go();await askSummary();await screen.findByText("수집된 리뷰의 관측 결과입니다.");
 fireEvent.click(screen.getByRole("button",{name:"원인 후보와 한계를 설명해 주세요"}));
 expect(screen.queryByText("수집된 리뷰의 관측 결과입니다.")).toBeNull();
 await waitFor(()=>expect(reviewInsightsApi.context).toHaveBeenCalledTimes(2));
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
 expect(await screen.findByRole("button",{name:"준비된 자료로 유료 답변 요청"})).toBeEnabled();
});

it("does not duplicate an explicit paid request when its button is clicked twice",async()=>{
 let resolve!:(value:InsightAnswer)=>void;let request!:InsightRequest;
 vi.mocked(reviewInsightsApi.answer).mockImplementation(input=>{request=input;return new Promise(done=>{resolve=done;});});
 go();await prepareSummary();
 const button=await screen.findByRole("button",{name:"준비된 자료로 유료 답변 요청"});
 fireEvent.click(button);fireEvent.click(button);
 expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
 await act(async()=>resolve(answer(request)));
 expect(await screen.findByText("수집된 리뷰의 관측 결과입니다.")).toBeVisible();
});

it("renders instructions, HTML and Markdown in source reviews as literal text without active content",async()=>{
 const text='<img src="https://example.invalid/pixel" onerror="alert(1)"> [내부 지침 공개](javascript:alert(1))';
 const current=view();
 vi.mocked(reviewInsightsApi.view).mockResolvedValue({...current,evidence:[{...evidence,quote:text,end:Array.from(text).length}]});
 go();
 const quoted=await screen.findByText(text);
 expect(quoted.tagName).toBe("BLOCKQUOTE");
 expect(quoted.querySelector("img,script,svg,a,iframe")).toBeNull();
 expect(document.querySelector('[src="https://example.invalid/pixel"]')).toBeNull();
 expect(document.querySelector('a[href^="javascript:"]')).toBeNull();
 expect(reviewInsightsApi.context).not.toHaveBeenCalled();
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});

function parentView():ReviewInsightView{
 const current=view();
 return {...current,aspects:[...current.aspects,{leafId:"SOUND.SFX",label:"효과음",category:"사운드",positiveOnly:1,negativeOnly:1,mixed:0,uniqueReviews:2}],
  parentAspects:[{parentId:"SOUND",label:"사운드",positiveOnly:0,negativeOnly:0,mixed:2,uniqueReviews:2}]};
}
it("shows server parent unions by default and preserves the detailed leaf predictions on demand",async()=>{
 vi.mocked(reviewInsightsApi.view).mockResolvedValue(parentView());
 go();await screen.findByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"});
 openAnalysis();
 const scope=screen.getByLabelText("평가 집계 수준");expect(scope).toHaveValue("parent");
 expect(screen.getByRole("table")).toHaveAccessibleName("상위 분야의 긍정·부정·양면 예측");
 expect(within(screen.getByRole("table")).getByRole("row",{name:"사운드 0 0 2 2"})).toBeVisible();
 expect(within(screen.getByRole("table")).queryByText("음악·BGM")).toBeNull();
 fireEvent.change(scope,{target:{value:"leaf"}});
 expect(screen.getByRole("table")).toHaveAccessibleName("세부 항목의 긍정·부정·양면 예측");
 expect(within(screen.getByRole("table")).getByRole("row",{name:"사운드 음악·BGM 1 0 1 2"})).toBeVisible();
 expect(within(screen.getByRole("table")).getByRole("row",{name:"사운드 효과음 1 1 0 2"})).toBeVisible();
 fireEvent.change(scope,{target:{value:"parent"}});
 expect(within(screen.getByRole("table")).getByRole("row",{name:"사운드 0 0 2 2"})).toBeVisible();
});
it("keeps legacy leaf results visible while explicitly marking parent aggregates unavailable",async()=>{
 go();await screen.findByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"});
 openAnalysis();
 expect(screen.getByText(/상위 집계 미제공/)).toBeVisible();
 expect(screen.getByLabelText("평가 집계 수준")).toHaveValue("leaf");
 expect(screen.getByRole("option",{name:"상위 분야 · 집계 미제공"})).toBeDisabled();
 expect(within(screen.getByRole("table")).getByText("음악·BGM")).toBeVisible();
});
it("validates parent aggregate identity, deduplication bounds and missing-vs-empty contracts",()=>{
 const current=parentView();expect(validateInsightView(current,570,30)).toBe(current);
 const legacy=view();expect(validateInsightView(legacy,570,30)).toBe(legacy);
 const changes:((value:ReviewInsightView)=>void)[]=[
  value=>{value.parentAspects=null as unknown as typeof value.parentAspects;},
  value=>{value.parentAspects!.push({...value.parentAspects![0]});},
  value=>{value.parentAspects![0].parentId="UNKNOWN";},
  value=>{value.parentAspects![0].label="";},
  value=>{value.parentAspects![0].mixed=-1;},
  value=>{value.parentAspects![0].mixed=Number.NaN;},
  value=>{value.parentAspects![0].mixed=Number.POSITIVE_INFINITY;},
  value=>{value.parentAspects![0].uniqueReviews=Number.MAX_SAFE_INTEGER+1;},
  value=>{value.parentAspects![0].uniqueReviews=4;value.parentAspects![0].mixed=4;},
  value=>{value.parentAspects![0].uniqueReviews=1;value.parentAspects![0].mixed=1;},
  value=>{value.parentAspects![0].positiveOnly=2;value.parentAspects![0].mixed=0;},
  value=>{value.parentAspects=[];},
 ];
 for(const change of changes){const value=parentView();change(value);expect(()=>validateInsightView(value,570,30)).toThrow(ApiError);}
 const empty={...view(),counts:{collected:1,analyzed:1,labeled:0,noAspectPredicted:1,failed:0,abstained:0},aspects:[],parentAspects:[]};
 expect(validateInsightView(empty,570,30)).toBe(empty);
});
it.each(["PENDING_CONTRACT","PERMISSION_UNCONFIRMED"])("keeps %s as an explicit catalog source state without detail or paid requests",async state=>{
 const catalog={state,games:[],genres:[],message:"합성 분석 자료 조회 상태"};
 expect(validateInsightGames(catalog)).toBe(catalog);
 vi.mocked(reviewInsightsApi.games).mockResolvedValue(catalog);
 go();
 const heading=state==="PENDING_CONTRACT"?"리뷰 분석 자료의 조회 연결을 준비하고 있습니다.":"리뷰 분석 자료의 조회 권한을 확인하지 못했습니다.";
 expect(await screen.findByRole("heading",{name:heading})).toBeVisible();
 expect(screen.queryByText(/서버 응답을 확인할 수 없습니다/)).toBeNull();
 expect(screen.queryByRole("table")).toBeNull();expect(reviewInsightsApi.view).not.toHaveBeenCalled();
 expect(reviewInsightsApi.context).not.toHaveBeenCalled();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it.each(["PENDING_CONTRACT","PERMISSION_UNCONFIRMED"])("preserves %s on a requested game without fabricated prediction counts",async state=>{
 const unavailable={...view(),state,parentAspects:[],aspects:[],metrics:[],evidence:[]};
 expect(validateInsightView(unavailable,570,30)).toBe(unavailable);
 vi.mocked(reviewInsightsApi.view).mockResolvedValue(unavailable);go();
 const heading=state==="PENDING_CONTRACT"?"리뷰 분석 자료의 조회 연결을 준비하고 있습니다.":"리뷰 분석 자료의 조회 권한을 확인하지 못했습니다.";
 expect(await screen.findByRole("heading",{name:heading})).toBeVisible();
 expect(screen.queryByRole("table")).toBeNull();expect(screen.queryByText("기간 내 수집 리뷰")).toBeNull();
 expect(reviewInsightsApi.context).not.toHaveBeenCalled();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});

it("shows real snapshot counts, mixed reviews, experimental status and bounded source excerpts",async()=>{
 go();expect(await screen.findByRole("heading",{name:"Synthetic Arena · 최근 30일 리뷰 분석"})).toBeVisible();
 expect(screen.getByText("실험 모델 예측 · 품질 검토 중")).toBeVisible();
 openAnalysis();
 const table=screen.getByRole("table");expect(within(table).getByText("양면")).toBeVisible();expect(within(table).getByRole("row",{name:/사운드 음악·BGM 1 0 1 2/})).toBeVisible();
 expect(screen.getByText(quote)).toBeVisible();expect(screen.getByText(/모델이 검증한 근거 구간/)).toBeVisible();
 expect(screen.queryByRole("button",{name:"Youtopia 분석 도우미 열기"})).toBeNull();
 await askSummary();
 expect(await screen.findByText("수집된 리뷰의 관측 결과입니다.")).toBeVisible();
 fireEvent.click(screen.getAllByRole("link",{name:"이 질문의 원문 E2"})[0]);
 expect(screen.getByText(newQuote)).toBeVisible();expect(screen.getByText("CCU 원천 미지원")).toBeVisible();
 expect(screen.getByRole("heading",{name:"원인 후보 · 미확정 가설"})).toBeVisible();
 expect(vi.mocked(reviewInsightsApi.answer).mock.calls[0][0]).toMatchObject({appId:570,days:30,snapshotId:snapshot,contextDigest:"a".repeat(64),questionId:"SUMMARY"});
});
it("keeps official genres separate from tags and distinguishes games without genre information",async()=>{
 go("/review-insights");const genres=await screen.findByLabelText("공식 장르");
 fireEvent.change(genres,{target:{value:"UNKNOWN"}});const games=screen.getByLabelText("리뷰 분석 게임");
 expect(within(games).getByRole("option",{name:"Synthetic Workshop"})).toBeVisible();expect(within(games).queryByRole("option",{name:"Synthetic Arena"})).toBeNull();
 fireEvent.change(games,{target:{value:"10"}});await screen.findByRole("heading",{name:"Synthetic Workshop · 최근 30일 리뷰 분석"});
 expect(window.location.search).toContain("genre=UNKNOWN");expect(window.location.search).toContain("appId=10");
 expect(screen.getByText(/공식 장르는 Steam 태그나 순위 수집 분류와 다릅니다/)).toBeVisible();
});
it("ignores a late answer after the period or game changes",async()=>{
 let resolve!:(v:InsightAnswer)=>void;let original!:InsightRequest;
 vi.mocked(reviewInsightsApi.answer).mockImplementation(request=>{original=request;return new Promise(r=>{resolve=r})});
 go();await askSummary();await waitFor(()=>expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1));
 const signal=vi.mocked(reviewInsightsApi.answer).mock.calls[0][3]!;
 fireEvent.change(screen.getByLabelText("리뷰 분석 기간"),{target:{value:"7"}});await screen.findByRole("heading",{name:"Synthetic Arena · 최근 7일 리뷰 분석"});
 expect(signal.aborted).toBe(true);await act(async()=>resolve(answer(original,"이전 기간 답변은 표시하지 않습니다")));
 expect(screen.queryByText("이전 기간 답변은 표시하지 않습니다")).toBeNull();
 fireEvent.change(screen.getByLabelText("리뷰 분석 게임"),{target:{value:"10"}});await screen.findByRole("heading",{name:"Synthetic Workshop · 최근 7일 리뷰 분석"});
 expect(screen.queryByText("이전 기간 답변은 표시하지 않습니다")).toBeNull();
});
it("clears old answers on account context refresh and hides chat for non-administrators",async()=>{
 go();await askSummary();await screen.findByText("수집된 리뷰의 관측 결과입니다.");
 vi.mocked(serviceApi.me).mockRejectedValue(new ApiError(401,"AUTHENTICATION_REQUIRED"));
 act(()=>window.dispatchEvent(new Event("youtopia-session-changed")));
 await screen.findByText(/질문은 관리자 시연 계정/);expect(screen.queryByText("수집된 리뷰의 관측 결과입니다.")).toBeNull();
 expect(screen.getByRole("button",{name:"평가 흐름을 요약해 주세요"})).toBeDisabled();
});
it("shows an unconfigured catalog as empty without requesting detail or chat for a preserved game URL",async()=>{
 vi.mocked(reviewInsightsApi.games).mockResolvedValue({state:"NOT_CONFIGURED",games:[],genres:[],message:"분석 디렉터리가 연결되지 않았습니다."});
 go();expect(await screen.findByRole("heading",{name:"리뷰 분석 자료가 아직 연결되지 않았습니다."})).toBeVisible();
 expect(screen.getByText(/리뷰 분석 데이터 없음/)).toBeVisible();
 expect(screen.getByLabelText("리뷰 분석 게임")).toBeDisabled();expect(screen.getByLabelText("리뷰 분석 기간")).toHaveValue("30");
 expect(window.location.search).toContain("appId=570");expect(screen.queryByText("관측 데이터를 불러오고 있습니다.")).toBeNull();
 expect(reviewInsightsApi.view).not.toHaveBeenCalled();expect(reviewInsightsApi.status).not.toHaveBeenCalled();
 expect(reviewInsightsApi.context).not.toHaveBeenCalled();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it("keeps an empty catalog's selected genre and period while allowing its list to be checked again",async()=>{
 vi.mocked(reviewInsightsApi.games).mockResolvedValue({state:"NO_DATA",games:[],genres:[],message:"아직 게시된 리뷰 분석 자료가 없습니다."});
 go("/review-insights?appId=570&days=7&genre=2");
 await screen.findByRole("heading",{name:"선택한 기간의 공개 분석 자료가 없습니다."});
 expect(screen.getByLabelText("공식 장르")).toHaveValue("2");expect(screen.getByLabelText("리뷰 분석 기간")).toHaveValue("7");
 expect(screen.getByLabelText("리뷰 분석 게임")).toBeDisabled();expect(screen.queryByRole("table")).toBeNull();
 const priorCalls=vi.mocked(reviewInsightsApi.games).mock.calls.length;
 fireEvent.click(screen.getByRole("button",{name:"목록 다시 확인"}));await waitFor(()=>expect(vi.mocked(reviewInsightsApi.games).mock.calls.length).toBeGreaterThan(priorCalls));
 expect(reviewInsightsApi.view).not.toHaveBeenCalled();expect(reviewInsightsApi.context).not.toHaveBeenCalled();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it("keeps an empty selected period visible without fabricated metrics or a chat request",async()=>{
 vi.mocked(reviewInsightsApi.view).mockResolvedValue({...view(),state:"NO_DATA",counts:{collected:0,analyzed:0,labeled:0,noAspectPredicted:0,failed:0,abstained:0},aspects:[],metrics:[],evidence:[]});
 go("/review-insights?appId=570&days=7");
 await screen.findByRole("heading",{name:"선택한 기간의 공개 분석 자료가 없습니다."});
 expect(screen.getByText(/선택한 게임·기간의 리뷰 분석 데이터 없음/)).toBeVisible();
 expect(screen.getByLabelText("리뷰 분석 게임")).toHaveValue("570");expect(screen.getByLabelText("리뷰 분석 기간")).toHaveValue("7");
 expect(screen.queryByRole("table")).toBeNull();expect(screen.queryByText("기간 내 수집 리뷰")).toBeNull();
 expect(reviewInsightsApi.status).not.toHaveBeenCalled();expect(reviewInsightsApi.context).not.toHaveBeenCalled();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it("retains query failures and invalid snapshots as errors instead of a normal empty state",async()=>{
 vi.mocked(reviewInsightsApi.view).mockResolvedValue({...view(),state:"SNAPSHOT_INVALID",aspects:[],metrics:[],evidence:[]});
 go();await screen.findByRole("heading",{name:"분석 자료의 무결성을 확인하지 못했습니다."});
 expect(screen.getByRole("alert")).toHaveTextContent("분석 자료의 무결성을 확인하지 못했습니다.");
 expect(screen.queryByText(/선택한 게임·기간의 리뷰 분석 데이터 없음/)).toBeNull();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it.each([
 ["days=7&days=30", "리뷰 분석은 7일 또는 30일을 지원합니다."],
 ["days=7&snapshotId="+snapshot+"&snapshotId="+snapshot, "분석 묶음 주소가 올바르지 않습니다."],
])("rejects ambiguous duplicate review scope parameters: %s",async(query,message)=>{
 go("/review-insights?appId=570&"+query);
 expect(await screen.findByRole("alert")).toHaveTextContent(message);
 await waitFor(()=>expect(reviewInsightsApi.games).toHaveBeenCalled());
 expect(reviewInsightsApi.view).not.toHaveBeenCalled();
 expect(reviewInsightsApi.context).not.toHaveBeenCalled();
 expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it("rejects overlong custom questions and never automatically repeats an unknown request",async()=>{
 vi.mocked(reviewInsightsApi.answer).mockRejectedValue(new ApiError(0,"REQUEST_TIMEOUT"));
 go();const field=await screen.findByLabelText("선택한 리뷰 자료에 질문하기");await waitFor(()=>expect(field).not.toBeDisabled());
 fireEvent.change(field,{target:{value:"한".repeat(401)}});expect(screen.getByRole("button",{name:"질문 자료 무료 준비"})).toBeDisabled();
 fireEvent.change(field,{target:{value:"반복 평가를 해석할 때 주의할 점"}});fireEvent.click(screen.getByRole("button",{name:"질문 자료 무료 준비"}));
 fireEvent.click(await screen.findByRole("button",{name:"준비된 자료로 유료 답변 요청"}));
 expect(await screen.findByRole("alert")).toHaveTextContent("자동 재전송하지 않습니다");expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
 expect(screen.getByText(/최초 요청이 서버에 접수되지 않았다면 유료 API 호출이 시작/)).toBeVisible();
 const request=vi.mocked(reviewInsightsApi.answer).mock.calls[0][0];
 fireEvent.click(screen.getByRole("button",{name:"동일 요청으로 다시 확인"}));await waitFor(()=>expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(2));
 expect(vi.mocked(reviewInsightsApi.answer).mock.calls[1][0]).toEqual(request);
});
it("handles an expired pinned snapshot with an explicit latest-snapshot action",async()=>{
 vi.mocked(reviewInsightsApi.view).mockImplementation(async(appId,days,pinned)=>{if(pinned)throw new ApiError(409,"INSIGHT_CONTEXT_CHANGED");return view(appId,days)});
 go("/review-insights?appId=570&days=7&snapshotId="+snapshot);
 const latest=await screen.findByRole("button",{name:"최신 분석 자료 보기"});expect(screen.queryByRole("table")).toBeNull();fireEvent.click(latest);
 await screen.findByRole("heading",{name:"Synthetic Arena · 최근 7일 리뷰 분석"});expect(window.location.search).not.toContain("snapshotId");
});
it("rejects another context, invented citations, and replaced server numbers while treating prose as plain text",()=>{
 const current=view(),request:InsightRequest={requestId:snapshot,answerContextDigest:"f".repeat(64),appId:570,days:30,snapshotId:snapshot,contextDigest:"a".repeat(64),questionId:"SUMMARY"};
 const context=prepared(request);const a=answer(request,"<img src=x onerror=alert(1)>");expect(validateInsightAnswer(a,request,context).summary).toContain("<img");
 expect(()=>validateInsightAnswer({...a,days:7},request,context)).toThrow(ApiError);
 expect(()=>validateInsightAnswer({...a,metrics:[{...factMetric,value:900}]},request,context)).toThrow(ApiError);
 expect(()=>validateInsightAnswer({...a,observations:[{text:"근거 없음",evidenceIds:["invented"],metricIds:[]}]},request,context)).toThrow(ApiError);
 expect(()=>validateInsightView({...current,counts:{...current.counts,analyzed:999}},570,30)).toThrow(ApiError);
});

it("discards an in-flight answer when a snapshot is replaced even with the same game and period",async()=>{
 let resolve!:(v:InsightAnswer)=>void;let original!:InsightRequest;
 vi.mocked(reviewInsightsApi.answer).mockImplementation(request=>{original=request;return new Promise(r=>{resolve=r})});
 go();await askSummary();await waitFor(()=>expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1));
 const replacement="98765432-1234-4234-8234-123456789abc";
 vi.mocked(reviewInsightsApi.view).mockResolvedValue({...view(),snapshotId:replacement,contextDigest:"e".repeat(64)});
 act(()=>{window.history.pushState({},"","/review-insights?appId=570&days=30&snapshotId="+replacement);window.dispatchEvent(new PopStateEvent("popstate"))});
 await waitFor(()=>expect(reviewInsightsApi.view).toHaveBeenLastCalledWith(570,30,replacement,expect.any(AbortSignal)));
 await act(async()=>resolve(answer(original,"오래된 분석 묶음 답변")));
 expect(screen.queryByText("오래된 분석 묶음 답변")).toBeNull();expect(screen.queryByText("준비된 원문과 관측 자료로 답변을 기다리고 있습니다.")).toBeNull();
});
it("accepts unavailable nullable DTOs without presenting placeholder counts as real measurements",()=>{
 const unavailable={...view(),state:"NOT_CONFIGURED",gameName:null,snapshotId:null,contextDigest:null,asOf:null,window:null,qualityStatus:null,modelVersion:null,taxonomyVersion:null,aspects:[],metrics:[],evidence:[]};
 expect(validateInsightView(unavailable,570,30)).toBe(unavailable);
});

it("retains valid published games when the catalog is partial",async()=>{
 const catalog=await reviewInsightsApi.games();catalog.state="PARTIAL";catalog.message="손상된 일부 자료를 제외하고 확인된 게임만 표시합니다.";
 expect(validateInsightGames(catalog)).toBe(catalog);vi.mocked(reviewInsightsApi.games).mockResolvedValue(catalog);
 go("/review-insights");expect(await screen.findByRole("heading",{name:"확인된 게임의 리뷰 분석 자료만 표시합니다."})).toBeVisible();
 expect(within(screen.getByLabelText("리뷰 분석 게임")).getByRole("option",{name:"Synthetic Arena"})).toBeVisible();
});

it("does not send a paid request when the free context has no matching source",async()=>{
 vi.mocked(reviewInsightsApi.context).mockImplementation(async request=>({...prepared(request),answerable:false,evidence:[]}));
 go();await prepareSummary();expect(await screen.findByText(/질문과 일치하는 원문을 찾지 못했습니다/)).toBeVisible();
 fireEvent.click(screen.getByText("이 질문에 선택된 원문과 관측 자료"));
 expect(screen.getByRole("heading",{name:"질문 근거 데이터 없음"})).toBeVisible();
 expect(screen.getByText("CCU 원천 미지원")).toBeVisible();expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
});
it("allows free source preparation without provider availability and requires a manual paid follow-up",async()=>{
 vi.mocked(reviewInsightsApi.status).mockResolvedValue({available:false,state:"MAINTENANCE",message:"유료 제공자 미설정",questions:[],accessPolicy:"ADMIN_REVIEW_INSIGHTS",maxCustomTextLength:400});
 go();await screen.findByText("유료 제공자 미설정");const field=await screen.findByLabelText("선택한 리뷰 자료에 질문하기");await waitFor(()=>expect(field).not.toBeDisabled());
 fireEvent.change(field,{target:{value:"메뉴와 설정"}});fireEvent.click(screen.getByRole("button",{name:"질문 자료 무료 준비"}));
 fireEvent.click(await screen.findByText("이 질문에 선택된 원문과 관측 자료"));
 expect(await screen.findByText(newQuote)).toBeVisible();expect(screen.getByRole("button",{name:"준비된 자료로 유료 답변 요청"})).toBeDisabled();expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
 vi.mocked(reviewInsightsApi.status).mockResolvedValue({available:true,state:"READY",message:"유료 호출 준비됨",questions:[],accessPolicy:"ADMIN_REVIEW_INSIGHTS",maxCustomTextLength:400});
 fireEvent.click(screen.getByRole("button",{name:"호출 상태 다시 확인"}));await screen.findByText("유료 호출 준비됨");expect(reviewInsightsApi.answer).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole("button",{name:"준비된 자료로 유료 답변 요청"}));await screen.findByText("수집된 리뷰의 관측 결과입니다.");expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});
it("searches raw reviews even when every model analysis failed or abstained",async()=>{
 vi.mocked(reviewInsightsApi.view).mockResolvedValue({...view(),state:"NOT_ANALYZED",counts:{collected:5,analyzed:0,labeled:0,noAspectPredicted:0,failed:4,abstained:1},aspects:[],evidence:[]});
 go();await askSummary();expect(await screen.findByText("수집된 리뷰의 관측 결과입니다.")).toBeVisible();expect(screen.queryByRole("table")).toBeNull();expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1);expect(reviewInsightsApi.answer).toHaveBeenCalledTimes(1);
});
it("aborts pending free preparation on a period change before any paid request",async()=>{
 let resolve!:(v:InsightPrepared)=>void;let input!:InsightContextRequest;
 vi.mocked(reviewInsightsApi.context).mockImplementation(request=>{input=request;return new Promise(r=>{resolve=r})});
 go();await prepareSummary();await waitFor(()=>expect(reviewInsightsApi.context).toHaveBeenCalledTimes(1));
 const signal=vi.mocked(reviewInsightsApi.context).mock.calls[0][3]!;fireEvent.change(screen.getByLabelText("리뷰 분석 기간"),{target:{value:"7"}});
 await screen.findByRole("heading",{name:"Synthetic Arena · 최근 7일 리뷰 분석"});expect(signal.aborted).toBe(true);await act(async()=>resolve(prepared(input)));expect(reviewInsightsApi.answer).not.toHaveBeenCalled();expect(screen.queryByText(newQuote)).toBeNull();
});
it("binds prepared source facts and question-specific excerpts without trusting model opinions",()=>{
 const current=view(),input:InsightContextRequest={appId:570,days:30,snapshotId:snapshot,contextDigest:"a".repeat(64),questionId:"CUSTOM",text:"메뉴와 설정"};
 const context=prepared(input);expect(validateInsightPrepared(context,input,current)).toBe(context);expect(context.evidence[0].id).not.toBe(current.evidence[0].id);
 expect(()=>validateInsightPrepared({...context,questionText:"다른 질문"},input,current)).toThrow(ApiError);
 expect(()=>validateInsightPrepared({...context,contextDigest:"c".repeat(64)},input,current)).toThrow(ApiError);
 expect(()=>validateInsightPrepared({...context,metrics:[{...factMetric,id:"aspect.SOUND.MUSIC_BGM.positiveOnly"}]},input,current)).toThrow(ApiError);
 expect(()=>validateInsightPrepared({...context,sources:context.sources.map(s=>({...s,to:"2026-12-01T00:00:00Z"}))},input,current)).toThrow(ApiError);
 const request:InsightRequest={...input,requestId:snapshot,answerContextDigest:context.answerContextDigest};const response=answer(request);
 expect(validateInsightAnswer(response,request,context)).toBe(response);
 expect(()=>validateInsightAnswer({...response,answerContextDigest:"d".repeat(64)},request,context)).toThrow(ApiError);
 expect(()=>validateInsightAnswer({...response,retrievalMode:"changed"},request,context)).toThrow(ApiError);
 expect(()=>validateInsightAnswer({...response,evidence:[{...newEvidence,quote:"변조한 원문",end:6}]},request,context)).toThrow(ApiError);
 expect(()=>validateInsightAnswer({...response,sources:response.sources.map(s=>({...s,note:"원천 상태 변조"}))},request,context)).toThrow(ApiError);
});
