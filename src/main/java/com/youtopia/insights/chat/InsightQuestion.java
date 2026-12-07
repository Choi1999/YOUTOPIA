package com.youtopia.insights.chat;

import com.youtopia.chat.PromptSafety;

public enum InsightQuestion {
    SUMMARY("이 게임 리뷰의 주요 평가를 설명해 주세요."),
    CAUSES("이 평가가 나온 원인 후보와 확인할 점은 무엇인가요?"),
    IMPROVEMENTS("개선안을 검토한다면 무엇부터 살펴보면 좋을까요?"),
    REVIEW_ACTIVITY("최근 작성 리뷰 수와 수집 범위를 설명해 주세요."),
    CUSTOM("직접 질문");
    public final String text;
    InsightQuestion(String text){this.text=text;}
    static final String ACTIVITY_MODE="OBSERVED_REVIEW_ACTIVITY_METRICS";
    /** Routing only: preserve the literal question for the signed context. Mixed questions still need source excerpts. */
    boolean activityMetricRequest(String input){
        if(this==REVIEW_ACTIVITY)return true;
        if(this!=CUSTOM||input==null)return false;
        String compact=input.replaceAll("[\\s?？.!。]", "");
        return compact.matches("(?:최근|선택기간(?:의)?)?(?:작성된|작성)?리뷰(?:가)?(?:수|개수|건수|몇개|몇건|몇개나늘었어|몇개늘었어|몇건늘었어)(?:는|가|를)?(?:야|인가요|얼마야|어떻게돼|알려줘|알려주세요|설명해줘|보여줘)?");
    }
    public String input(String custom){
        if(this==CUSTOM){
            if(custom==null||custom.isBlank()||custom.codePointCount(0,custom.length())>400
                ||custom.codePoints().anyMatch(c->c>=0xD800&&c<=0xDFFF))throw new IllegalArgumentException("Invalid insight question");
            PromptSafety.checkQuestion(custom);
            return custom;
        }
        if(custom!=null&&!custom.isBlank())throw new IllegalArgumentException("Unexpected custom question");
        return text;
    }
}
