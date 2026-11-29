package com.youtopia.insights.chat;

public enum InsightQuestion {
    SUMMARY("이 게임 리뷰의 주요 평가를 설명해 주세요."),
    CAUSES("이 평가가 나온 원인 후보와 확인할 점은 무엇인가요?"),
    IMPROVEMENTS("개선안을 검토한다면 무엇부터 살펴보면 좋을까요?"),
    CUSTOM("직접 질문");
    public final String text;
    InsightQuestion(String text){this.text=text;}
    public String input(String custom){
        if(this==CUSTOM){if(custom==null||custom.isBlank()||custom.codePointCount(0,custom.length())>400||custom.codePoints().anyMatch(c->c>=0xD800&&c<=0xDFFF))throw new IllegalArgumentException("Invalid insight question");return custom;}
        if(custom!=null&&!custom.isBlank())throw new IllegalArgumentException("Unexpected custom question");
        return text;
    }
}
