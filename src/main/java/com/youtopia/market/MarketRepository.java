package com.youtopia.market;

import java.util.List;
import java.util.Optional;

/** Reads persisted EDA result views only; never invokes collection or refresh. */
public interface MarketRepository {
    String state();
    List<MarketInsights.Scope> scopes();
    Optional<MarketInsights.View> snapshot(String profile,long tagId,String runId);
    List<MarketInsights.Benchmark> benchmarks(String profile,long tagId,String runId);
}
