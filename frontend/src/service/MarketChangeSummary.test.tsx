import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { MarketChangeSummary } from "./MarketChangeSummary";
import { marketNumber, type MarketMetric, type MarketView } from "./marketInsightsApi";

function metric(id: string, value: string | null): MarketMetric {
  return { id, label: id, value, unit: id.endsWith("Percent") ? "%" : "명", denominator: "10", state: value === null ? "UNAVAILABLE" : "AVAILABLE", reason: value === null ? "NOT_AVAILABLE" : null };
}

function view(): MarketView {
  const selected = { appId: 1, gameName: "합성 비교 게임", alignedSlots: 10, pairedSlots: 10,
    metrics: [metric("game.changeAbsolute", "-5"), metric("game.changePercent", "-5")] };
  return {
    state: "READY", profile: "synthetic-7d", tagId: 1, tagName: "합성 태그", runId: "1", windowDays: 7, slotSeconds: 3600,
    window: { from: "2026-11-23T00:00:00Z", to: "2026-11-30T00:00:00Z", previousFrom: "2026-11-16T00:00:00Z" },
    asOf: "2026-11-30T00:00:00Z", membershipCapturedAt: "2026-11-30T00:00:00Z",
    population: "CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM", calculationVersion: "tag-ccu-exact-slots-v1", minGameCoverage: "0.8", minCompleteSlotCoverage: "0.8",
    coverage: { targetGames: 3, eligibleGames: 2, excludedGames: 1, expectedSlots: 12, completeSlots: 10, completeSlotCoverage: "0.8333333333", pairedSlots: 10, pairedSlotCoverage: "0.8333333333" },
    comparisonState: "READY", metrics: [metric("ccu.meanTotal", "999"), metric("comparison.currentMean", "600"), metric("comparison.previousMean", "500"), metric("comparison.changeAbsolute", "100"), metric("comparison.changePercent", "20"), metric("concentration.top1Percent", "60"), metric("concentration.top3Percent", "100")],
    selectedAppId: 1, selectedGame: selected, benchmarks: [selected], limitations: [], contextDigest: "a".repeat(64),
  };
}

function show(current: MarketView) {
  render(<MarketChangeSummary view={current} format={(value, unit) => marketNumber(value) + (unit === "%" ? "%" : unit ? " " + unit : "")} />);
}

function card(title: string) {
  return within(screen.getByRole("heading", { name: title }).closest("article")!);
}

it("moves focus from a summary reference to its evidence section without requesting an answer", () => {
  render(<><MarketChangeSummary view={view()} format={marketNumber} /><section id="market-coverage" tabIndex={-1}>합성 집계 범위</section></>);
  fireEvent.click(screen.getByRole("link", { name: "집계 범위 확인" }));
  expect(screen.getByText("합성 집계 범위")).toHaveFocus();
});

it("explains paired statistics and divergent game movement without substituting the whole-window mean", () => {
  show(view());
  const group = card("같은 게임군의 기간 변화");
  expect(group.getByText(/이전 500 명 → 현재 600 명/)).toBeVisible();
  expect(group.getByText(/절대 증감 100 명 · 증감률 20%/)).toBeVisible();
  expect(group.queryByText(/999/)).toBeNull();
  expect(screen.getByText("선택 게임과 포함 게임군의 변화 방향이 다릅니다.")).toBeVisible();
  expect(screen.getByText(/제외된 1개 게임의 규모와 변화는 알 수 없습니다/)).toBeVisible();
  expect(card("상위 게임에 모인 접속 규모").getByText(/상위 한 게임 60% · 상위 최대 세 게임 100%/)).toBeVisible();
  expect(screen.getByRole("link", { name: "기간 비교 통계 확인" })).toHaveAttribute("href", "#market-comparison");
  expect(screen.getByRole("link", { name: "게임별 통계 확인" })).toHaveAttribute("href", "#market-selected-game");
});

it("keeps a real zero baseline and zero observed total distinct from unavailable rates and shares", () => {
  const current = view();
  current.comparisonState = "ZERO_BASELINE";
  current.metrics = [metric("ccu.meanTotal", "0.000"), metric("comparison.currentMean", "0"), metric("comparison.previousMean", "0"), metric("comparison.changeAbsolute", "-0.000"), metric("comparison.changePercent", null), metric("concentration.top1Percent", null), metric("concentration.top3Percent", null)];
  current.selectedGame = null;
  current.selectedAppId = null;
  show(current);
  expect(card("같은 게임군의 기간 변화").getByText("변하지 않았습니다")).toBeVisible();
  expect(screen.getByText(/이전 비교 평균은 실제 0명입니다/)).toBeVisible();
  expect(screen.getByText(/관측된 평균 합산 동시접속자 수는 실제 0명입니다/)).toBeVisible();
  expect(screen.queryByText(/증감률 0%/)).toBeNull();
  expect(screen.getByRole("link", { name: "게임별 통계 확인" })).toHaveAttribute("href", "#market-benchmarks");
});

it("does not describe direction when paired observations are insufficient even if metrics remain in a response", () => {
  const current = view();
  current.comparisonState = "INSUFFICIENT_PAIRED_SLOTS";
  current.coverage.pairedSlots = 0;
  show(current);
  expect(screen.getByText(/양쪽 기간의 대응 관측이 부족해 변화 방향을 판단할 수 없습니다/)).toBeVisible();
  expect(card("같은 게임군의 기간 변화").queryByText(/절대 증감/)).toBeNull();
  expect(screen.getByText(/합성 비교 게임의 대응 시점 비교가 없어/)).toBeVisible();
  expect(screen.queryByText("선택 게임과 포함 게임군의 변화 방향이 다릅니다.")).toBeNull();
});

it("withholds change and concentration conclusions for an ineligible group", () => {
  const current = view();
  current.state = "NO_ELIGIBLE_GAMES";
  current.comparisonState = "NO_ELIGIBLE_GAMES";
  current.coverage.eligibleGames = 0;
  current.coverage.excludedGames = 3;
  show(current);
  expect(screen.getByText(/관측 조건을 충족한 비교 게임이 없어 기간 변화를 요약하지 않습니다/)).toBeVisible();
  expect(screen.getByText(/미제공을 0%로 표시하지 않습니다/)).toBeVisible();
  expect(screen.queryByText(/상위 한 게임 60%/)).toBeNull();
});

it("preserves the direction of tiny nonzero decimal changes without a floating-point threshold", () => {
  const current = view();
  current.metrics = [metric("comparison.changeAbsolute", "-0.0000000000000000001")];
  current.selectedGame!.metrics = [metric("game.changeAbsolute", "0")];
  show(current);
  expect(card("같은 게임군의 기간 변화").getByText("감소했습니다")).toBeVisible();
  expect(card("선택 게임과 게임군의 움직임").getByText("변하지 않았습니다")).toBeVisible();
  expect(screen.getByText("선택 게임과 포함 게임군의 변화 방향이 다릅니다.")).toBeVisible();
});
