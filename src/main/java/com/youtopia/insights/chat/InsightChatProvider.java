package com.youtopia.insights.chat;

import com.youtopia.insights.ReviewInsights.*;
import com.youtopia.insights.InsightContext.Prepared;
import java.util.List;

public interface InsightChatProvider {
    record Point(String text,List<String> evidenceIds,List<String> metricIds) {}
    record Result(String summary,List<Point> observations,List<Point> interpretations,List<Point> causeCandidates,
        List<Point> recommendations,List<String> limitations) {}
    record Context(InsightQuestion question,String questionText,View view,Prepared prepared) {
        public List<Metric> metrics(){return prepared.metrics();}
        public List<Evidence> evidence(){return prepared.evidence();}
    }
    Result answer(Context context);
}
