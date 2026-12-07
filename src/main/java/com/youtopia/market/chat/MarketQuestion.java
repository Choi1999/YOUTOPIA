package com.youtopia.market.chat;

import com.youtopia.chat.PromptSafety;

public enum MarketQuestion {
    SUMMARY("선택한 태그의 관측 규모와 분포를 설명해 주세요."),
    GROWTH("같은 게임군과 대응 관측 시점의 이전 기간 비교를 설명해 주세요."),
    CONCENTRATION("선택한 태그의 상위 게임 편중을 설명해 주세요."),
    BENCHMARK("선택한 게임의 비교 게임군 내 위치를 설명해 주세요."),
    CUSTOM("");
    public final String text;
    MarketQuestion(String text){this.text=text;}
    public String input(String value){
        if(this!=CUSTOM){if(value!=null&&!value.isBlank())throw new IllegalArgumentException("Fixed market question does not accept text");return text;}
        if(value==null||value.isBlank()||value.codePointCount(0,value.length())>400
            ||value.codePoints().anyMatch(c->c>=0xD800&&c<=0xDFFF||Character.isISOControl(c)&&c!='\n'&&c!='\t'))
            throw new IllegalArgumentException("Invalid market question");
        PromptSafety.checkQuestion(value);
        return value;
    }
}
