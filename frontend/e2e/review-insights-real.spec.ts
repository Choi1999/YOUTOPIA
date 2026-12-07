import {expect,test} from "@playwright/test";

// Real packaged Spring HTTP + Redis sessions, with the explicit runner's
// invented snapshot. No route mocking, source reviews, or paid provider calls.
test("shipped review snapshot renders unique counts, period changes and actual access policy",async({page})=>{
  test.skip(process.env.YOUTOPIA_REAL_E2E!=="true","Requires the isolated packaged-JAR runner");
  await page.goto("/review-insights?appId=570&days=7");
  await expect(page.getByRole("heading",{name:"Packaged Synthetic Game · 최근 7일 리뷰 분석"})).toBeVisible();
  await expect(page.getByText("실험 모델 예측 · 품질 검토 중",{exact:true})).toBeVisible();
  const counts=page.locator(".review-counts").filter({hasText:"기간 내 수집 리뷰"});
  await expect(counts).toContainText("기간 내 수집 리뷰2");
  await expect(counts).toContainText("항목 예측 리뷰1");
  await expect(page.getByLabel("평가 집계 수준")).toHaveValue("parent");
  await expect(page.getByRole("table")).toHaveAccessibleName("상위 분야의 긍정·부정·양면 예측");
  const parent=page.getByRole("row").filter({has:page.getByRole("rowheader",{name:"사운드",exact:true})});
  await expect(parent.getByRole("cell")).toHaveText(["1","0","0","1"]);
  await expect(page.getByText("😀 합성 테스트: 음악이 좋습니다.",{exact:true})).toBeVisible();
  await expect(page.getByText(/질문은 관리자 시연 계정/)).toBeVisible();
  const response=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/v1/review-insights/games/570"&&new URL(r.url()).searchParams.get("days")==="30");
  await page.getByRole("combobox",{name:"리뷰 분석 기간"}).selectOption("30");
  expect((await response).status()).toBe(200);
  await expect(page.getByRole("heading",{name:"Packaged Synthetic Game · 최근 30일 리뷰 분석"})).toBeVisible();
  await expect(counts).toContainText("기간 내 수집 리뷰3");
  await expect(page.getByLabel("평가 집계 수준")).toHaveValue("parent");
  await expect(parent.getByRole("cell")).toHaveText(["1","0","1","2"]);
  await page.getByLabel("평가 집계 수준").selectOption("leaf");
  const row=page.getByRole("row").filter({has:page.getByRole("rowheader",{name:/음악·BGM/})});
  await expect(row.getByRole("cell")).toHaveText(["1","0","1","2"]);
  await page.getByRole("combobox",{name:"공식 장르"}).selectOption("UNKNOWN");
  await expect(page.getByRole("combobox",{name:"리뷰 분석 게임"}).getByRole("option")).toHaveCount(1);
  await page.goto("/review-insights?appId=730&days=7");
  await expect(page.getByRole("heading",{name:"선택한 기간의 공개 분석 자료가 없습니다."})).toBeVisible();
  const catalog=await page.request.get("/api/v1/review-insights/games");
  expect(catalog.status()).toBe(200);
  expect((await catalog.json()).games).toHaveLength(1);
});

test("administrator prepares actual Spring source context without a paid key or answer request",async({page})=>{
  test.skip(process.env.YOUTOPIA_REAL_E2E!=="true","Requires the isolated packaged-JAR runner");
  let paidRequests=0;
  page.on("request",r=>{if(new URL(r.url()).pathname==="/api/v1/review-insights/chat/answers")paidRequests++;});
  await page.goto("/admin/login");
  await page.getByLabel("관리자 로그인명",{exact:true}).fill("browser_operator");
  await page.getByLabel("비밀번호",{exact:true}).fill("synthetic browser operator password 1234");
  await page.getByRole("button",{name:"로그인",exact:true}).click();
  await expect(page.getByRole("heading",{name:"관리자 · 서비스 이용 현황"})).toBeVisible();
  await page.goto("/review-insights?appId=570&days=7");
  await page.getByLabel("선택한 리뷰 자료에 질문하기").fill("음악");
  const preparation=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/v1/review-insights/chat/context");
  await page.getByRole("button",{name:"질문 자료 무료 준비",exact:true}).click();
  const response=await preparation;expect(response.status()).toBe(200);
  const context=await response.json();
  expect(context.answerable).toBe(true);
  expect(context.metrics.every((m:{id:string})=>!m.id.startsWith("aspect."))).toBe(true);
  expect(context.sources.map((s:{source:string})=>s.source).sort()).toEqual(["STEAM_CCU","STEAM_REVIEW_PUBLICATION","STEAM_REVIEW_SNAPSHOT","YOUTUBE_PUBLISHED_VIDEO"]);
  const publication=context.sources.filter((s:{source:string})=>s.source==="STEAM_REVIEW_PUBLICATION");
  expect(publication).toHaveLength(1);
  expect(publication[0]).toMatchObject({state:"PARTIAL",from:"2026-11-23T00:00:00Z",to:"2026-11-30T00:00:00Z",observedAt:null,
    population:"SNAPSHOT_SCOPED_DISTINCT_REVIEW_PUBLICATIONS_BY_CREATED_AT",metricIds:["reviews.published.currentWindow"]});
  const publications=context.metrics.filter((m:{id:string})=>m.id==="reviews.published.currentWindow");
  expect(publications).toHaveLength(1);
  expect(publications[0]).toMatchObject({value:2,denominator:2});
  await expect(page.getByRole("heading",{name:"이 질문에 연결된 관측 자료"})).toBeVisible();
  await expect(page.getByText(/무료 자료 준비를 마쳤습니다/)).toBeVisible();
  expect(paidRequests).toBe(0);
  await page.getByLabel("선택한 리뷰 자료에 질문하기").fill("quantumxyzunmatchedtopic");
  await page.getByRole("button",{name:"질문 자료 무료 준비",exact:true}).click();
  await expect(page.getByText(/질문과 일치하는 원문을 찾지 못했습니다/)).toBeVisible();
  expect(paidRequests).toBe(0);
});
