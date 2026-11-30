package com.youtopia.insights.chat;

import com.youtopia.api.QueryParameters;
import com.youtopia.chat.ChatAccessPolicy;
import com.youtopia.insights.InsightContext;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/review-insights/chat")
public class InsightChatController {
    public record Question(String id, String text) {}

    public record Status(
        boolean available,
        String state,
        String message,
        List<Question> questions,
        String accessPolicy,
        int maxCustomTextLength,
        boolean activityAvailable
    ) {}

    public record Request(
        @NotNull UUID requestId,
        @Min(1) @Max(4294967295L) long appId,
        int days,
        @NotNull UUID snapshotId,
        @NotNull @Pattern(regexp = "[0-9a-f]{64}") String contextDigest,
        @NotNull @Pattern(regexp = "[0-9a-f]{64}") String answerContextDigest,
        @NotNull InsightQuestion questionId,
        @Size(max = 800) String text
    ) {}

    public record ContextRequest(
        @Min(1) @Max(4294967295L) long appId,
        int days,
        @NotNull UUID snapshotId,
        @NotNull @Pattern(regexp = "[0-9a-f]{64}") String contextDigest,
        @NotNull InsightQuestion questionId,
        @Size(max = 800) String text
    ) {}

    private final InsightChatService service;
    private final ChatAccessPolicy access;

    public InsightChatController(InsightChatService service, ChatAccessPolicy access) {
        this.service = service;
        this.access = access;
    }

    @GetMapping("/status")
    public Status status(HttpServletRequest request, HttpServletResponse response) {
        QueryParameters.only(request);
        response.setHeader("Cache-Control", "no-store");
        String state = service.readiness(access.require(request));
        String message = switch (state) {
            case "READY" -> "선택한 게임의 공개 리뷰 분석 자료로 설명합니다.";
            case "TOTAL_LIMIT" -> "소개·리뷰 인사이트 공통 누적 호출 한도에 도달했습니다.";
            case "ADMIN_RATE_LIMIT" -> "공통 분당 호출 한도에 도달했습니다. 잠시 후 확인해 주세요.";
            case "BUSY" -> "다른 응답을 처리 중입니다.";
            default -> "리뷰 인사이트 챗봇을 현재 사용할 수 없습니다.";
        };
        return new Status(
            state.equals("READY"), state, message,
            Arrays.stream(InsightQuestion.values())
                .filter(question -> question != InsightQuestion.CUSTOM)
                .map(question -> new Question(question.name(), question.text))
                .toList(),
            "ADMIN_REVIEW_INSIGHTS", 400, service.activityAvailable()
        );
    }

    @PostMapping("/context")
    public InsightContext.Prepared context(
        @Valid @RequestBody ContextRequest body,
        HttpServletRequest request,
        HttpServletResponse response
    ) {
        QueryParameters.only(request);
        response.setHeader("Cache-Control", "no-store");
        return service.prepare(
            access.require(request), body.appId(), body.days(), body.snapshotId(),
            body.contextDigest(), body.questionId(), body.text()
        );
    }

    @PostMapping("/answers")
    public InsightChatService.Answer answer(
        @Valid @RequestBody Request body,
        HttpServletRequest request,
        HttpServletResponse response
    ) {
        QueryParameters.only(request);
        response.setHeader("Cache-Control", "no-store");
        return service.answer(
            access.require(request), body.requestId(), body.appId(), body.days(), body.snapshotId(),
            body.contextDigest(), body.answerContextDigest(), body.questionId(), body.text()
        );
    }
}
