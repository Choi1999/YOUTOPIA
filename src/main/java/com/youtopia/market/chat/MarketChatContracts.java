package com.youtopia.market.chat;

import com.youtopia.market.MarketInsights.*;
import java.util.*;

public final class MarketChatContracts {
    private MarketChatContracts() {}
    public static final String BASIS="TAG_MARKET_EDA_RUN";
    public static final String ACCESS_POLICY="ADMIN_MARKET_INSIGHTS";
    public record Prepared(String profile,long tagId,String runId,Long appId,String contextDigest,String answerContextDigest,
                           String questionId,String questionText,boolean answerable,String reason,List<Metric> metrics,
                           Coverage coverage,Window window,List<String> limitations) {
        public Prepared { metrics=List.copyOf(metrics);limitations=List.copyOf(limitations); }
    }
    public record Answer(UUID requestId,MarketQuestion questionId,boolean replayed,String basis,
                         String profile,long tagId,String runId,Long appId,String contextDigest,String answerContextDigest,
                         String questionText,String summary,List<MarketChatProvider.Point> observations,
                         List<MarketChatProvider.Point> interpretations,List<MarketChatProvider.Point> causeCandidates,
                         List<MarketChatProvider.Point> recommendations,List<Metric> metrics,Coverage coverage,
                         Window window,List<String> limitations) {
        public Answer { observations=List.copyOf(observations);interpretations=List.copyOf(interpretations);
            causeCandidates=List.copyOf(causeCandidates);recommendations=List.copyOf(recommendations);
            metrics=List.copyOf(metrics);limitations=List.copyOf(limitations); }
    }
    /** Prefix the selected game's IDs so a tag metric cannot silently cite another game's value. */
    public static List<Metric> metrics(View view){
        var values=new ArrayList<Metric>(view.metrics());
        if(view.selectedGame()!=null)for(var m:view.selectedGame().metrics())values.add(new Metric("selected."+m.id(),
            "선택 게임 · "+m.label(),m.value(),m.unit(),m.denominator(),m.state(),m.reason()));
        return values.stream().sorted(Comparator.comparing(Metric::id)).toList();
    }
}
