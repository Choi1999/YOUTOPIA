package com.youtopia.market.chat;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public final class MarketChatSettings {
    final String key,model;private final boolean enabled;
    public MarketChatSettings(@Value("${youtopia.eda.chat.enabled:false}")boolean enabled,
        @Value("${youtopia.eda.chat.api-key:${youtopia.chat.api-key:}}")String key,
        @Value("${youtopia.eda.chat.model:gpt-6-luna}")String model){this.enabled=enabled;this.key=key;this.model=model;}
    public boolean configured(){return enabled&&key!=null&&!key.isBlank()&&key.chars().allMatch(c->c>32&&c<127)
        &&model!=null&&model.matches("[A-Za-z0-9][A-Za-z0-9._-]{0,127}");}
    @Override public String toString(){return "MarketChatSettings[redacted]";}
}
