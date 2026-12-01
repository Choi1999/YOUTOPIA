package com.youtopia.market;

import com.youtopia.api.QueryParameters;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/v1/market-insights")
public class MarketInsightController {
    private final MarketInsightService service;
    public MarketInsightController(MarketInsightService service){this.service=service;}
    @GetMapping("/scopes")
    public ResponseEntity<MarketInsights.Catalog> scopes(HttpServletRequest request){
        QueryParameters.only(request);return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.catalog());
    }
    @GetMapping
    public ResponseEntity<MarketInsights.View> view(@RequestParam String profile,@RequestParam String tagId,
        @RequestParam(required=false)String runId,@RequestParam(required=false)String appId,HttpServletRequest request){
        QueryParameters.only(request,"profile","tagId","runId","appId");
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.view(profile,id(tagId),runId,appId==null?null:id(appId)));
    }
    private static long id(String value){
        if(value==null||!value.matches("[1-9][0-9]{0,9}"))throw new IllegalArgumentException("Invalid market scope");
        long result=Long.parseLong(value);if(result>4294967295L)throw new IllegalArgumentException("Invalid market scope");return result;
    }
}
