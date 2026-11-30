package com.youtopia.market.chat;

import com.youtopia.market.MarketInsights.*;
import java.util.List;

public interface MarketChatProvider {
    record Point(String text,List<String> metricIds) {}
    record Result(String summary,List<Point> observations,List<Point> interpretations,List<Point> causeCandidates,
                  List<Point> recommendations,List<String> limitations) {}
    record Context(MarketQuestion question,String questionText,View view,MarketChatContracts.Prepared prepared) {
        public List<Metric> metrics(){return prepared.metrics();}
    }
    Result answer(Context context);
}
