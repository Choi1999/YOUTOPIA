package com.youtopia.insights.chat;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public final class InsightChatSettings {
    final String key,model;private final boolean enabled;
    public InsightChatSettings(@Value("${youtopia.insights.chat.enabled:false}")boolean enabled,
        @Value("${youtopia.insights.chat.api-key:${youtopia.chat.api-key:}}")String key,
        @Value("${youtopia.insights.chat.model:gpt-6-luna}")String model){this.enabled=enabled;this.key=key;this.model=model;}
    public boolean configured(){return enabled&&!key.isBlank()&&key.chars().allMatch(c->c>32&&c<127)
        &&model.matches("[A-Za-z0-9][A-Za-z0-9._-]{0,127}");}
    public boolean enabled(){return enabled;}
    @Override public String toString(){return "InsightChatSettings[redacted]";}
}
