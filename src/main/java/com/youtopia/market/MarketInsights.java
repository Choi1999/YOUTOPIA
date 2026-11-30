package com.youtopia.market;

import java.time.Instant;
import java.util.List;

/** Persisted EDA facts. Decimal and run identities stay strings across the browser boundary. */
public final class MarketInsights {
    private MarketInsights() {}
    public record Scope(String profile,long tagId,String tagName,String sourceLanguage,String runId,
                        int windowDays,Instant asOf,String state) {}
    public record Catalog(String state,List<Scope> scopes,String message) {
        public Catalog { scopes=List.copyOf(scopes); }
    }
    public record Window(Instant from,Instant to,Instant previousFrom) {}
    public record Coverage(int targetGames,int eligibleGames,int excludedGames,long expectedSlots,
                           long completeSlots,String completeSlotCoverage,long pairedSlots,String pairedSlotCoverage) {}
    public record Metric(String id,String label,String value,String unit,String denominator,String state,String reason) {}
    public record Benchmark(long appId,String gameName,long alignedSlots,long pairedSlots,List<Metric> metrics) {
        public Benchmark { metrics=List.copyOf(metrics); }
    }
    public record View(String state,String profile,long tagId,String tagName,String runId,int windowDays,int slotSeconds,
                       Window window,Instant asOf,Instant membershipCapturedAt,String population,String calculationVersion,
                       String minGameCoverage,String minCompleteSlotCoverage,Coverage coverage,String comparisonState,List<Metric> metrics,List<Benchmark> benchmarks,
                       Long selectedAppId,Benchmark selectedGame,List<String> limitations,String contextDigest) {
        public View { metrics=List.copyOf(metrics);benchmarks=List.copyOf(benchmarks);limitations=List.copyOf(limitations); }
    }
}
