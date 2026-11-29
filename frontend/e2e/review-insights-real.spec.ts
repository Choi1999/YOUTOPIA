import {expect,test} from "@playwright/test";

// Real packaged Spring HTTP + Redis sessions, with the explicit runner's
// invented snapshot. No route mocking, source reviews, or paid provider calls.
test("shipped review snapshot renders unique counts, period changes and actual access policy",async({page})=>{
  test.skip(process.env.YOUTOPIA_REAL_E2E!=="true","Requires the isolated packaged-JAR runner");
  await page.goto("/review-insights?appId=570&days=7");
  await expect(page.getByRole("heading",{name:"Packaged Synthetic Game · 최근 7일 리뷰 분석"})).toBeVisible();
  await expect(page.getByText("실험 모델 예측 · 품질 검토 중",{exact:true})).toBeVisible();
  await expect(page.locator(".review-counts")).toContainText("기간 내 수집 리뷰2");
  await expect(page.locator(".review-counts")).toContainText("항목 예측 리뷰1");
  await expect(page.getByText("😀 합성 테스트: 음악이 좋습니다.",{exact:true})).toBeVisible();
  await expect(page.getByText(/질문은 관리자 시연 계정/)).toBeVisible();
  const response=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/v1/review-insights/games/570"&&new URL(r.url()).searchParams.get("days")==="30");
  await page.getByRole("combobox",{name:"리뷰 분석 기간"}).selectOption("30");
  expect((await response).status()).toBe(200);
  await expect(page.getByRole("heading",{name:"Packaged Synthetic Game · 최근 30일 리뷰 분석"})).toBeVisible();
  await expect(page.locator(".review-counts")).toContainText("기간 내 수집 리뷰3");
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
