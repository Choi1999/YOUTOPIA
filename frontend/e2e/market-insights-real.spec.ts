import {expect,test} from "@playwright/test";

// Real packaged Spring/PostgreSQL/Redis using the explicit runner's synthetic
// EDA run. No HTTP route stubbing, operational rows or paid calls.
const scope="profile=packaged-market-7d&tagId=19&runId=9001";

test("shipped market EDA renders decimal and signed facts with its actual eligible cohort",async({page},testInfo)=>{
 test.skip(process.env.YOUTOPIA_REAL_E2E!=="true","Requires the isolated packaged-JAR runner");
 let paidRequests=0;page.on("request",request=>{if(new URL(request.url()).pathname==="/api/v1/market-insights/chat/answers")++paidRequests;});
 await page.goto("/market-insights?"+scope);
 await expect(page.getByRole("heading",{name:"합성 시장 태그 · 7일 고정 관측",exact:true})).toBeVisible();
 await expect(page.getByText(/달력 주간이나 현재 시각 기준의 실시간 값과 구분/)).toBeVisible();
 await expect(page.getByRole("article",{name:"같은 공통 슬롯의 평균 합산 CCU",exact:true}).locator("strong")).toHaveText("40.125 명");
 await expect(page.getByRole("article",{name:"포함 게임 평균 CCU의 중앙값",exact:true}).locator("strong")).toHaveText("20.0625 명");
 await expect(page.getByRole("article",{name:"같은 게임군·대응 슬롯의 CCU 증감",exact:true}).locator("strong")).toHaveText("−9.875 명");
 const coverage=page.getByRole("region",{name:"집계 범위와 관측 충족률"});
 await expect(coverage).toContainText("대상 게임3");await expect(coverage).toContainText("분석 포함 게임2");await expect(coverage).toContainText("제외 게임1");
 await expect(page.getByText(/Steam 전체나 이 태그의 모든 게임을 대표하지 않습니다/)).toBeVisible();
 await expect(page.getByText(/질문은 관리자 시연 계정/)).toBeVisible();
 const response=await page.request.get("/api/v1/market-insights?"+scope);
 expect(response.status()).toBe(200);const facts=await response.json();
 expect(facts.runId).toBe("9001");expect(facts.metrics.find((metric:{id:string})=>metric.id==="ccu.meanTotal").value).toBe("40.125");
 expect(facts.metrics.find((metric:{id:string})=>metric.id==="comparison.changeAbsolute").value).toBe("-9.875");
 expect(facts.coverage).toMatchObject({targetGames:3,eligibleGames:2,excludedGames:1});
 expect(paidRequests).toBe(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 await page.screenshot({path:testInfo.outputPath("real-market-eda-facts.png"),fullPage:true});
});

test("administrator prepares actual market metrics without a review snapshot or paid provider key",async({page})=>{
 test.skip(process.env.YOUTOPIA_REAL_E2E!=="true","Requires the isolated packaged-JAR runner");
 let paidRequests=0;page.on("request",request=>{if(new URL(request.url()).pathname==="/api/v1/market-insights/chat/answers")++paidRequests;});
 await page.goto("/admin/login");
 await page.getByLabel("관리자 로그인명",{exact:true}).fill("browser_operator");
 await page.getByLabel("비밀번호",{exact:true}).fill("synthetic browser operator password 1234");
 await page.getByRole("button",{name:"로그인",exact:true}).click();
 await expect(page.getByRole("heading",{name:"관리자 · 서비스 이용 현황"})).toBeVisible();
 await page.goto("/market-insights?"+scope+"&appId=730");
 const preparation=page.waitForResponse(response=>new URL(response.url()).pathname==="/api/v1/market-insights/chat/context");
 await page.getByRole("button",{name:"선택한 게임의 비교 게임군 내 위치를 설명해 주세요.",exact:true}).click();
 const response=await preparation;expect(response.status()).toBe(200);const context=await response.json();
 expect(context.answerable).toBe(true);expect(context.appId).toBe(730);expect(context.runId).toBe("9001");
 expect(context.metrics.some((metric:{id:string;state:string})=>metric.id==="selected.game.mean"&&metric.state==="AVAILABLE")).toBe(true);
 expect(context).not.toHaveProperty("evidence");expect(context).not.toHaveProperty("snapshotId");
 await expect(page.getByRole("region",{name:"질문에 준비된 통계"})).toBeVisible();
 await expect(page.getByText("질문 자료 준비 완료 · 유료 답변은 아직 요청하지 않았습니다.",{exact:true})).toBeVisible();
 await expect(page.getByRole("button",{name:"준비된 통계로 유료 답변 요청",exact:true})).toBeDisabled();
 expect(paidRequests).toBe(0);
});
