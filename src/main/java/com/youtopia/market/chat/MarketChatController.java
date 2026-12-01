package com.youtopia.market.chat;

import com.youtopia.api.QueryParameters;
import com.youtopia.chat.ChatAccessPolicy;
import jakarta.servlet.http.*;
import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import java.util.*;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/v1/market-insights/chat")
public class MarketChatController {
    public record Question(String id,String text) {}
    public record Status(boolean available,String state,String message,List<Question> questions,String accessPolicy,int maxCustomTextLength) {}
    public record ContextRequest(@NotBlank @Pattern(regexp="[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")String profile,
        @Min(1) @Max(4294967295L)long tagId,@NotBlank @Pattern(regexp="[1-9][0-9]{0,18}")String runId,
        @Min(1) @Max(4294967295L)Long appId,@NotNull @Pattern(regexp="[0-9a-f]{64}")String contextDigest,
        @NotNull MarketQuestion questionId,@Size(max=800)String text) {}
    public record Request(@NotNull UUID requestId,@NotBlank @Pattern(regexp="[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")String profile,
        @Min(1) @Max(4294967295L)long tagId,@NotBlank @Pattern(regexp="[1-9][0-9]{0,18}")String runId,
        @Min(1) @Max(4294967295L)Long appId,@NotNull @Pattern(regexp="[0-9a-f]{64}")String contextDigest,
        @NotNull @Pattern(regexp="[0-9a-f]{64}")String answerContextDigest,@NotNull MarketQuestion questionId,@Size(max=800)String text) {}
    private final MarketChatService service;private final ChatAccessPolicy access;
    public MarketChatController(MarketChatService service,ChatAccessPolicy access){this.service=service;this.access=access;}
    @GetMapping("/status")
    public Status status(HttpServletRequest request,HttpServletResponse response){
        QueryParameters.only(request);response.setHeader("Cache-Control","no-store");String state=service.readiness(access.require(request));
        String message=switch(state){case "READY"->"선택한 태그와 고정 집계의 실제 통계를 설명합니다.";case "TOTAL_LIMIT"->"소개·리뷰·시장 인사이트 공통 누적 호출 한도에 도달했습니다.";
            case "ADMIN_RATE_LIMIT"->"공통 분당 호출 한도에 도달했습니다. 잠시 후 확인해 주세요.";case "BUSY"->"다른 응답을 처리 중입니다.";default->"시장 인사이트 챗봇을 현재 사용할 수 없습니다.";};
        return new Status(state.equals("READY"),state,message,Arrays.stream(MarketQuestion.values()).filter(q->q!=MarketQuestion.CUSTOM)
            .map(q->new Question(q.name(),q.text)).toList(),MarketChatContracts.ACCESS_POLICY,400);
    }
    @PostMapping("/context")
    public MarketChatContracts.Prepared context(@Valid @RequestBody ContextRequest body,HttpServletRequest request,HttpServletResponse response){
        QueryParameters.only(request);response.setHeader("Cache-Control","no-store");
        return service.prepare(access.require(request),body.profile(),body.tagId(),body.runId(),body.appId(),body.contextDigest(),body.questionId(),body.text());
    }
    @PostMapping("/answers")
    public MarketChatContracts.Answer answer(@Valid @RequestBody Request body,HttpServletRequest request,HttpServletResponse response){
        QueryParameters.only(request);response.setHeader("Cache-Control","no-store");
        return service.answer(access.require(request),body.requestId(),body.profile(),body.tagId(),body.runId(),body.appId(),body.contextDigest(),body.answerContextDigest(),body.questionId(),body.text());
    }
}
