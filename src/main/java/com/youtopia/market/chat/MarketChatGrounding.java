package com.youtopia.market.chat;

import com.youtopia.chat.ChatFailure;
import com.youtopia.market.MarketInsights.*;
import java.math.BigDecimal;
import java.util.*;
import java.util.regex.Pattern;

/** Scope rules derived from the persisted run, not new market measurements. */
final class MarketChatGrounding {
    private MarketChatGrounding() {}
    private static final Pattern UP=Pattern.compile("증가(?:했|하였|합니다|하고 있|한 것으로)|늘(?:었|어났|어납니다)|상승(?:했|하였|합니다|하고 있)");
    private static final Pattern DOWN=Pattern.compile("감소(?:했|하였|합니다|하고 있|한 것으로)|줄(?:었|어들었|어듭니다)|하락(?:했|하였|합니다|하고 있)");
    private static final Pattern HISTORY=Pattern.compile("(?:연속|꾸준|지속적|장기|계절성|상승세|하락세|증가세|감소세|성장세|회복세|추세)|(?:이번\\s*주|지난\\s*주|지난주|전주|주간 평균)");
    private static final Pattern AUDIENCE=Pattern.compile("(?:난이도|난도|숙련|실력|초보|고수|입문자|완주자|플레이\\s*시간)");
    private static final Pattern CROSS_TAG=Pattern.compile("(?:다른|타|전체|모든)\\s*태그.{0,30}(?:보다|대비|비해|우수|열세|높|낮|성공|실패|증가|감소)");
    private static final Pattern MISSING_IS_ZERO=Pattern.compile("(?:제외|누락|미포함)(?:된)?\\s*게임.{0,25}(?:이용자|접속자|접속 규모|CCU).{0,15}(?:없습니다|영입니다|제로입니다)");
    private static final Pattern UNKNOWN=Pattern.compile("(?:아닙|아니며|않|없|못|불가|어렵|미상|미확인|미제공|필요|부족|판단을 보류|단정할 수)");
    private static final Pattern SUBJECTIVITY=Pattern.compile("난(?:이)?도.{0,25}(?:이용자층|숙련|선호|진행 조건).{0,25}(?:달라질 수|다를 수|달라집|차이가 있)");
    private static final Pattern SPELLED_NUMBER=Pattern.compile("(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|스무|백|천|만)\\s*(?:명|개|퍼센트|프로|일간|주간|개월|배)(?![가-힣])");
    private static final Pattern RATE=Pattern.compile("변화율|증감률|성장률");
    private static final Pattern PAIRED_SCOPE=Pattern.compile("대응 (?:구간|기간|슬롯)|비교 전용");
    private static final String CLAUSES="[。.!?;,\\n]+|지만|그러나|이며|하며";
    private static final Pattern DIRECTION_UNKNOWN=Pattern.compile("(?:증가|감소|상승|하락|늘|줄).{0,40}(?:(?:단정|확정|판단|확인|추정).{0,15}(?:수 없|불가|어렵|못)|알 수 없)");

    static List<String> limitations(View view){
        var result=new ArrayList<String>();
        result.add("집계는 기준 시각에서 거슬러 올라간 이동 관측 구간이며 달력 기준 주간 집계가 아닙니다. 현재와 직전 구간만으로 지속 추세나 계절성을 확인할 수 없습니다.");
        result.add("증감은 비교 전용 현재 평균과 이전 평균의 대응 슬롯으로 해석합니다. 현재 전체 구간 평균을 이전 평균과 직접 비교하지 않습니다.");
        result.add("미포함 게임은 이용자가 없다는 뜻이 아닙니다. 포함 게임군의 결과를 태그 전체 또는 다른 태그의 결과로 확대하지 않습니다.");
        if(view.coverage().excludedGames()>0)
            result.add("관측 기준을 충족한 일부 대상 게임만 포함됐습니다. 제외 게임의 규모와 변화 방향은 이 집계에서 알 수 없습니다.");
        if(view.selectedGame()!=null)
            result.add("선택 게임의 평균과 증감도 선택 태그의 공통·대응 슬롯 기준입니다. 같은 게임도 태그별 슬롯이 달라 값이 달라질 수 있으며 게임 전체의 보편적 추세가 아닙니다.");
        if(!"READY".equals(view.state()))
            result.add("통계 미제공은 실제 접속 규모가 영이거나 시장이 없다는 뜻이 아닙니다.");
        result.add("난이도 평가는 이용자층·숙련도·선호·진행 조건에 따라 달라집니다. 이 CCU 자료에는 해당 평가나 조건이 없으며 플레이시간으로 숙련도를 추정할 수 없습니다.");
        return List.copyOf(result);
    }

    static Map<String,Object> bounds(View view){
        var values=new LinkedHashMap<String,Object>();
        values.put("periodKind","ROLLING_WINDOW_NOT_CALENDAR_WEEK");
        values.put("intervalConvention","FROM_INCLUSIVE_TO_EXCLUSIVE");
        values.put("comparisonKind",view.window().previousFrom()==null?"NOT_REQUESTED":"ADJACENT_WINDOWS_USING_PAIRED_COMMON_SLOTS");
        values.put("availableComparisonWindowCount",Set.of("READY","ZERO_BASELINE").contains(view.comparisonState())?2:0);
        values.put("currentMeanMetricId","ccu.meanTotal");
        values.put("comparisonCurrentMeanMetricId","comparison.currentMean");
        values.put("comparisonPreviousMeanMetricId","comparison.previousMean");
        values.put("historicalTrendAvailable",false);
        values.put("calendarWeekAggregateAvailable",false);
        values.put("entireTargetCohortIncluded",view.coverage().targetGames()==view.coverage().eligibleGames());
        values.put("entireSteamOrTagMarketRepresented",false);
        values.put("excludedGamesAreUnknownNotZero",true);
        values.put("audienceSkillAndDifficultyEvidenceAvailable",false);
        if(view.selectedGame()!=null){
            values.put("selectedGameScope","SELECTED_TAG_COMMON_SLOTS_NOT_UNIVERSAL_APP_TREND");
            values.put("selectedGameAlignedSlots",view.selectedGame().alignedSlots());
            values.put("selectedGamePairedSlots",view.selectedGame().pairedSlots());
        }
        return Collections.unmodifiableMap(values);
    }

    /** Reject a few high-impact unsupported claims; this is not a semantic-accuracy proof. */
    static void prose(String text,MarketChatProvider.Context context){
        String remaining=withoutNames(text,context.view());
        if(SPELLED_NUMBER.matcher(remaining).find()||MISSING_IS_ZERO.matcher(remaining).find())throw new ChatFailure("PROVIDER_RESPONSE");
        // A caveat in one clause must not excuse an unsupported assertion in the next one.
        for(String sentence:remaining.split(CLAUSES)){
            if(UNKNOWN.matcher(sentence).find())continue;
            if(HISTORY.matcher(sentence).find()||AUDIENCE.matcher(sentence).find()&&!SUBJECTIVITY.matcher(sentence).find()
                ||CROSS_TAG.matcher(sentence).find())throw new ChatFailure("PROVIDER_RESPONSE");
        }
    }

    static void direction(String text,List<String> ids,MarketChatProvider.Context context){
        String remaining=withoutNames(text,context.view());
        boolean up=false,down=false;
        for(String clause:remaining.split(CLAUSES)){
            if(DIRECTION_UNKNOWN.matcher(clause).find())continue;
            up|=UP.matcher(clause).find();down|=DOWN.matcher(clause).find();
        }
        if(!up&&!down)return;
        // Keep each directional point about one comparison scope; the model can use separate points.
        if(up&&down||!PAIRED_SCOPE.matcher(remaining).find())throw new ChatFailure("PROVIDER_RESPONSE");
        boolean selectedMention=text.contains("선택 게임")||text.contains("이 게임")
            ||context.view().selectedGame()!=null&&text.contains(context.view().selectedGame().gameName());
        boolean groupMention=remaining.contains("게임군")||remaining.contains("태그")||remaining.contains("합산");
        var scopes=new LinkedHashSet<String>();
        for(String id:ids){
            if(id.equals("comparison.changeAbsolute")||id.equals("comparison.changePercent"))scopes.add("comparison.");
            if(id.equals("selected.game.changeAbsolute")||id.equals("selected.game.changePercent"))scopes.add("selected.game.");
        }
        if(scopes.size()!=1||selectedMention&&!scopes.contains("selected.game.")||groupMention&&!scopes.contains("comparison."))
            throw new ChatFailure("PROVIDER_RESPONSE");
        String scope=scopes.iterator().next();
        if(RATE.matcher(remaining).find()&&!ids.contains(scope+"changePercent"))throw new ChatFailure("PROVIDER_RESPONSE");
        var delta=context.metrics().stream().filter(m->m.id().equals(scope+"changeAbsolute")&&"AVAILABLE".equals(m.state())).findFirst()
            .orElseThrow(()->new ChatFailure("PROVIDER_RESPONSE"));
        int sign=new BigDecimal(delta.value()).signum();
        if(up&&sign<=0||down&&sign>=0)throw new ChatFailure("PROVIDER_RESPONSE");
    }

    private static String withoutNames(String text,View view){
        var names=new ArrayList<String>();names.add(view.tagName());if(view.selectedGame()!=null)names.add(view.selectedGame().gameName());
        names.sort(Comparator.comparingInt(String::length).reversed());
        String result=text;
        for(String name:names)if(name!=null&&!name.isBlank()&&name.codePoints().anyMatch(Character::isLetter))result=result.replace(name,"고유명사");
        return result;
    }
}
