package com.youtopia.insights;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Question-specific source context. Model opinions are not trusted observation facts. */
public final class InsightContext {
    private InsightContext() {}
    public record Retrieval(String state,String policy,String mode,List<ReviewInsights.Evidence> evidence,
                            List<String> limitations) {
        public Retrieval { evidence=List.copyOf(evidence);limitations=List.copyOf(limitations); }
    }
    public record SourceFact(String source,String state,Instant from,Instant to,Instant observedAt,
                             String population,List<String> metricIds,String note) {
        public SourceFact { metricIds=List.copyOf(metricIds); }
    }
    public record ObservationFacts(List<ReviewInsights.Metric> metrics,List<SourceFact> sources) {
        public ObservationFacts { metrics=List.copyOf(metrics);sources=List.copyOf(sources); }
    }
    public record Prepared(long appId,int days,UUID snapshotId,String contextDigest,String answerContextDigest,
                           String questionId,String questionText,String retrievalPolicy,String retrievalMode,
                           boolean answerable,List<ReviewInsights.Metric> metrics,List<ReviewInsights.Evidence> evidence,
                           List<SourceFact> sources,List<String> limitations) {
        public Prepared { metrics=List.copyOf(metrics);evidence=List.copyOf(evidence);sources=List.copyOf(sources);limitations=List.copyOf(limitations); }
    }
}
