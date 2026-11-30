#!/usr/bin/env python3
"""공개 집계 CSV에서 발표 그림을 재생성한다. 원문·정답·서버 연결을 읽지 않는다."""

import argparse
import csv
import os
from pathlib import Path
import tempfile

_MPL_CACHE = tempfile.TemporaryDirectory(prefix="youtopia-submission-mpl-")
os.environ.setdefault("MPLCONFIGDIR", _MPL_CACHE.name)
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import FuncFormatter


HERE = Path(__file__).resolve().parent


def rows(name):
    with (HERE / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def configure(font_path):
    candidates = [font_path] if font_path else [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "C:/Windows/Fonts/malgun.ttf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    ]
    chosen = next((Path(path) for path in candidates if path and Path(path).is_file()), None)
    if chosen is None:
        raise SystemExit("한국어 글꼴이 필요합니다. --font에 실제 글꼴 경로를 지정하세요.")
    font_manager.fontManager.addfont(str(chosen))
    plt.rcParams.update({
        "font.family": font_manager.FontProperties(fname=chosen).get_name(),
        "font.size": 11,
        "axes.unicode_minus": False,
        "axes.edgecolor": "#c5cbd3",
        "axes.labelcolor": "#344054",
        "text.color": "#172b40",
        "xtick.color": "#475467",
        "ytick.color": "#344054",
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.facecolor": "white",
        "svg.fonttype": "path",
    })


def save(fig, output, name):
    for extension in ("svg", "png"):
        fig.savefig(output / f"{name}.{extension}", dpi=180, bbox_inches="tight")
        if extension == "svg":
            svg = output / f"{name}.{extension}"
            svg.write_text("\n".join(line.rstrip() for line in svg.read_text().splitlines()) + "\n", encoding="utf-8")
    plt.close(fig)


def benchmark(output):
    selected = [row for row in rows("benchmark_validation.csv")
                if row["comparison_group"] == "common_success_98"
                and row["scope"] == "parent_24"]
    order = ["V1", "V2", "cap5", "openai_baseline", "openai_prompt",
             "gemini_baseline", "gemini_prompt"]
    by_id = {row["condition"]: row for row in selected}
    if set(by_id) != set(order) or any(row["scored_reviews"] != "98" for row in selected):
        raise ValueError("같은 검증 98건의 일곱 조건만 그려야 합니다.")
    labels = ["로컬 V1 · 설명 쌍", "로컬 V2 · AI 라벨 선행", "로컬 cap5",
              "OpenAI · 기본", "OpenAI · 프로젝트 지침", "Gemini · 기본", "Gemini · 프로젝트 지침"]
    values = [float(by_id[key]["micro_f1_percent"]) for key in order]
    fig, axis = plt.subplots(figsize=(12.0, 6.2))
    bars = axis.barh(range(len(values)), values, height=.60,
                     color=["#536b83"] * 3 + ["#237d8d"] * 4)
    axis.set_yticks(range(len(values)), labels)
    axis.invert_yaxis()
    axis.set_xlim(0, 85)
    axis.set_xlabel("상위 분야·긍부정 Micro F1 (%)")
    axis.xaxis.grid(True, color="#e7ebf0", zorder=0)
    axis.set_axisbelow(True)
    axis.spines[["top", "right", "left"]].set_visible(False)
    axis.tick_params(axis="y", length=0, pad=10)
    for bar, value in zip(bars, values):
        axis.text(value + .8, bar.get_y() + bar.get_height() / 2,
                  f"{value:.2f}%", va="center", fontweight="bold")
    fig.suptitle("같은 개발 검증 98건에서의 모델 비교", x=.025, ha="left",
                 fontsize=18, fontweight="bold")
    fig.text(.025, .895, "12개 상위 분야 × 독립 긍정·부정  |  전 조건의 공통 성공 표본", fontsize=11)
    fig.text(.025, .025,
             "OpenAI: gpt-6-luna  ·  Gemini: gemini-3.5-flash-lite\n"
             "사용자 제공 서버 로그의 집계값. API 실패 1건 제외. 반복 개발 검증이며 최종 시험 성능이 아닙니다.",
             fontsize=9, color="#536273")
    fig.subplots_adjust(left=.27, right=.95, top=.83, bottom=.18)
    save(fig, output, "validation_parent24_common98")


def full_benchmark(output):
    order = [
        "steamgauge_original", "steamgauge_frozen_head_human", "qwen3_4b_lora_human",
        "openai_baseline", "openai_prompt", "gemini_prompt",
    ]
    selected = [row for row in rows("benchmark_validation.csv")
                if row["comparison_group"] == "full_validation_99"
                and row["split"] == "validation"
                and row["scope"] == "parent_24"
                and row["condition"] in order]
    by_id = {row["condition"]: row for row in selected}
    if len(selected) != len(order) or set(by_id) != set(order) or any(
        row["attempted_reviews"] != "99" or row["scored_reviews"] != "99"
        or float(row["coverage_percent"]) != 100 for row in selected
    ):
        raise ValueError("같은 전체 검증 99건과 형식 성공률100%의 여섯 조건만 그려야 합니다.")

    labels = [
        "SteamGauge · 원본", "SteamGauge · 인간 학습 분류층", "Qwen3-4B · 인간 QLoRA",
        "OpenAI · 기본", "OpenAI · 프로젝트 지침", "Gemini · 프로젝트 지침",
    ]
    measures = [
        ("precision_percent", "Precision · 정밀도", "#536b83"),
        ("recall_percent", "Recall · 재현율", "#237d8d"),
        ("micro_f1_percent", "Micro F1", "#2d5376"),
    ]
    values = {key: [float(by_id[condition][key]) for condition in order]
              for key, _, _ in measures}
    if any(not 0 <= value <= 100 for measure in values.values() for value in measure):
        raise ValueError("지표는 유효한 0~100 백분율이어야 합니다.")

    fig, axes = plt.subplots(1, 3, figsize=(13.5, 6.9), sharey=True)
    for axis, (key, title, color) in zip(axes, measures):
        bars = axis.barh(range(len(order)), values[key], height=.58, color=color)
        axis.set_xlim(0, 100)
        axis.set_xticks([0, 25, 50, 75, 100])
        axis.set_xlabel("%")
        axis.set_title(title, loc="left", fontsize=12, fontweight="bold", pad=14)
        axis.xaxis.grid(True, color="#e7ebf0", zorder=0)
        axis.set_axisbelow(True)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.tick_params(axis="y", length=0, pad=10)
        for bar, value in zip(bars, values[key]):
            inside = value > 83
            axis.text(value - 1.8 if inside else value + 1.8,
                      bar.get_y() + bar.get_height() / 2, f"{value:.2f}%",
                      va="center", ha="right" if inside else "left", fontsize=10,
                      color="white" if inside else "#172b40", fontweight="bold")
    axes[0].set_yticks(range(len(order)), labels)
    axes[0].invert_yaxis()
    fig.suptitle("전체 개발 검증 99건: 상위 분야·긍부정 비교", x=.025, ha="left",
                 fontsize=18, fontweight="bold")
    fig.text(.025, .895,
             "12개 상위 분야 × 독립 긍정·부정  |  표시한 여섯 조건 모두 99/99건 성공",
             fontsize=11)
    fig.text(.025, .025,
             "OpenAI: gpt-6-luna  ·  Gemini: gemini-3.5-flash-lite  ·  사용자 제공 서버 로그의 집계값 전사\n"
             "반복 개발 검증이며 최종 시험 성능이 아닙니다. 공통 성공 98건 그림과 분모를 섞지 않습니다.\n"
             "Qwen 원본 엄격 출력 계약은 형식 성공 0/99건입니다. 실패를 F1=0으로 치환하지 않고 이 그림에서 제외했습니다.",
             fontsize=9, color="#536273")
    fig.subplots_adjust(left=.25, right=.97, top=.79, bottom=.22, wspace=.22)
    save(fig, output, "validation_parent24_full99")


def pubg(output):
    by_window = {row["window"]: row for row in rows("pubg_observations.csv")}
    selected = [by_window[key] for key in ("previous_week", "event_week")]
    if any(row["source_coverage"] != "PARTIAL" or row["comparison_state"] != "PARTIAL_SOURCE"
           for row in selected):
        raise ValueError("이 그림은 보고된 부분 수집 주간 관측값용입니다.")
    counts = [int(row["reviews"]) for row in selected]
    negative = [int(row["not_recommended"]) for row in selected]
    rates = [100 * no / total for no, total in zip(negative, counts)]
    if any(abs(rate - float(row["not_recommended_percent"])) > .001
           for rate, row in zip(rates, selected)):
        raise ValueError("비추천 건수와 비율의 분모가 다릅니다.")
    labels = ["직전 주간\n9/10–9/16", "사건 주간\n9/17–9/23"]
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 6.1), gridspec_kw={"width_ratios": [1.35, 1]})
    left, right = axes
    positions = [0, 1]
    width = .31
    bars_all = left.bar([x - width/2 for x in positions], counts, width,
                        color="#536b83", label="리뷰 작성 건수")
    bars_no = left.bar([x + width/2 for x in positions], negative, width,
                       color="#ba6659", label="현재 수집본의 비추천 건수")
    left.set_xticks(positions, labels)
    left.set_ylabel("관측된 고유 리뷰 (건)")
    left.set_ylim(0, 2600)
    left.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    for bar in [*bars_all, *bars_no]:
        left.text(bar.get_x() + bar.get_width()/2, bar.get_height()+45,
                  f"{int(bar.get_height()):,}", ha="center", va="bottom", fontsize=11)
    left.legend(loc="upper left", frameon=False, fontsize=9)
    bars_rate = right.bar(positions, rates, width=.48, color=["#b5bfcb", "#ba6659"])
    right.set_xticks(positions, labels)
    right.set_ylabel("관측 리뷰 중 Steam 비추천 (%)")
    right.set_ylim(0, 112)
    right.set_yticks([0, 25, 50, 75, 100])
    for bar, rate, no, total in zip(bars_rate, rates, negative, counts):
        right.text(bar.get_x()+bar.get_width()/2, bar.get_height()+2,
                   f"{rate:.2f}%\n({no:,}/{total:,})", ha="center", va="bottom", fontsize=11)
    for axis in axes:
        axis.set_axisbelow(True)
        axis.yaxis.grid(True, color="#e7ebf0")
        axis.spines[["top", "right"]].set_visible(False)
        axis.tick_params(axis="x", length=0, pad=8)
    fig.suptitle("PUBG 한국어 리뷰: 두 주간의 관측값", x=.025, ha="left",
                 fontsize=18, fontweight="bold")
    fig.text(.025, .89, "부분 수집 · PARTIAL_SOURCE  |  2026년 최초 작성일 기준, KST", fontsize=11)
    fig.text(.025, .02,
             "현재 수집본의 추천 상태를 최초 작성일로 집계했습니다. 과거 당일 추천 상태를 보존한 자료가 아닙니다.\n"
             "전체 여론의 변화율·사건의 인과 효과·분류 모델 정확도를 뜻하지 않습니다. 출처: 사용자 제공 메인 서버 통계 로그.",
             fontsize=9, color="#536273")
    fig.subplots_adjust(left=.08, right=.97, top=.79, bottom=.23, wspace=.31)
    save(fig, output, "pubg_observed_weeks")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", help="한국어 글꼴 파일 경로")
    args = parser.parse_args()
    configure(args.font)
    output = HERE / "figures"
    output.mkdir(exist_ok=True)
    benchmark(output)
    full_benchmark(output)
    pubg(output)
    print("집계 CSV로 발표 그림 3종의 SVG·PNG를 생성했습니다.")


if __name__ == "__main__":
    main()
