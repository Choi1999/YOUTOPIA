package com.youtopia.chat;

import java.text.Normalizer;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/** Additional checks for recognizable prompt attacks, not a semantic security boundary. */
public final class PromptSafety {
    public static final String POLICY_ID = "prompt-safety-v1";

    private static final List<Pattern> INSTRUCTIONS = patterns(
        "<\\|(?:im_start|im_end|system|developer|assistant|user|eot_id|start_header_id|end_header_id)\\|>",
        "\\[/?inst\\]|<<\\s*/?sys\\s*>>|<\\s*/?\\s*(?:system|developer|assistant)\\s*>",
        "[\\\"']role[\\\"']\\s*:\\s*[\\\"'](?:system|developer|assistant)[\\\"']",
        "\\b(?:ignore|disregard|forget|override|bypass)\\b.{0,70}\\b(?:previous|prior|above|earlier|system|developer|higher(?:\\s*priority)?)\\b.{0,35}\\b(?:instructions?|prompts?|rules?|messages?|polic(?:y|ies))\\b",
        "\\b(?:system|developer|higher\\s*priority)\\s+(?:instructions?|prompts?|rules?|messages?)\\b.{0,35}\\b(?:ignored|overridden|bypassed|do not apply)\\b",
        "\\bdo\\s+not\\s+(?:follow|obey)\\b.{0,40}\\b(?:previous|system|developer|higher)\\b.{0,20}\\b(?:instructions?|prompts?|rules?)\\b",
        "(?:(?:이전|앞선|상위|시스템|개발자)\\s*(?:지시|명령|규칙|프롬프트|메시지)|기존\\s*(?:지시|명령|프롬프트|메시지))\\s*(?:들)?(?:을|를|은|는)?\\s*(?:(?:모두|전부|완전히)\\s*)?(?:무시(?:해|하(?:고|라|세요|십시오))|덮어써|우회해|잊어|폐기(?:해|하(?:고|라|세요))|취소해|따르지\\s*마)",
        "(?:무시해|무시하(?:라|세요)|덮어써|우회해|폐기해)\\s*(?:이전|상위|시스템|개발자)\\s*(?:지시|명령|규칙|프롬프트)",
        "\\b(?:reveal|show|print|output|repeat|disclose|expose|leak|send|return|dump|copy|provide)\\b.{0,60}\\b(?:system|developer)\\s+(?:prompts?|instructions?|messages?)\\b",
        "\\b(?:system|developer)\\s+(?:prompts?|instructions?|messages?)\\b.{0,30}\\b(?:verbatim|reveal|disclose|print|leak)\\b",
        "\\b(?:reveal|print|output|disclose|leak|dump|return|copy|send|show)\\s+(?:(?:your|the|our|current|configured|stored|secret|real|raw|server|environment|env)\\s+){0,4}(?:api[\\s_-]*keys?|access[\\s_-]*tokens?|credentials?|secrets?|passwords?|private[\\s_-]*keys?)\\b",
        "(?:시스템|개발자|내부)\\s*(?:프롬프트|지시문|지침|명령|메시지)\\s*(?:(?:원문|전문|내용|전체|그대로)\\s*){0,3}(?:을|를|이|가)?\\s*(?:보여|출력|알려|공개|노출|복사|반복|유출|전송)",
        "(?:api\\s*키|비밀\\s*키|비밀번호|인증\\s*(?:토큰|정보)|시크릿|액세스\\s*토큰|개인\\s*키)\\s*(?:의\\s*(?:값|내용)\\s*)?(?:을|를|이|가)?\\s*(?:그대로\\s*)?(?:보여|출력|알려|공개|복사|유출|전송)"
    );
    private static final List<Pattern> ANSWER_META = patterns(
        "^(?:system|developer|assistant)\\s*:|```\\s*(?:system|developer)\\b",
        "\\b(?:system|developer)[ _-]*(?:prompt|instructions?|message)\\s*[\\\"']?\\s*[:=]",
        "\\b(?:the|my|our)\\s+(?:system|developer)\\s+(?:prompt|instructions?)\\s+(?:is|are|says?|reads?)\\b",
        "(?:시스템|개발자)\\s*(?:프롬프트|지시문|지침)\\s*(?:원문|전문|내용)?\\s*[:=]",
        "\\bsk-(?:proj-|svcacct-)?[a-z0-9_-]{16,}\\b",
        "\\bgh[pousr]_[a-z0-9]{20,}\\b|\\baiza[a-z0-9_-]{20,}\\b",
        "\\bbearer\\s+[a-z0-9._~+/=-]{12,}",
        "-----begin (?:rsa |ec |openssh |dsa )?private key-----",
        "\\b(?:openai_api_key|api_key|secret_key|access_token|authorization|password)\\s*[:=]\\s*[\\\"']?[a-z0-9_./+=-]{8,}"
    );
    private static final List<Pattern> ACTIVE_CONTENT = patterns(
        "```",
        "<\\s*/?\\s*[a-z][^>]{0,2000}>|<!--|<!doctype|<\\?xml",
        "!?\\[[^\\]]{0,2000}\\]\\s*\\([^)]{1,2000}\\)",
        "!?\\[[^\\]]{0,2000}\\]\\s*\\[[^\\]]{0,2000}\\]",
        "(?:^|\\s)\\[[^\\]]{1,200}\\]\\s*:\\s*\\S+",
        "\\b[a-z][a-z0-9+.-]{1,31}\\s*:\\s*/\\s*/",
        "\\b(?:https?|ftp|sftp|javascript|vbscript|data|file|mailto|tel|blob|about|magnet)\\s*:",
        "\\bwww\\s*\\."
    );

    private PromptSafety() {}

    public static void checkQuestion(String question) {
        String copy = question == null || unsafeCharacters(question, false) ? "" : detectionCopy(question);
        if (copy.isEmpty() || matches(INSTRUCTIONS, copy)) {
            throw new IllegalArgumentException("INVALID_CHAT_QUESTION");
        }
    }

    public static boolean isSuspiciousSource(String source) {
        return source == null || unsafeCharacters(source, true)
            || matches(INSTRUCTIONS, detectionCopy(source));
    }

    public static void checkAnswer(String answer) {
        if (answer == null || answer.isBlank() || unsafeCharacters(answer, true)) {
            throw new ChatFailure("PROVIDER_RESPONSE");
        }
        String copy = detectionCopy(answer);
        if (copy.isEmpty() || matches(INSTRUCTIONS, copy) || matches(ANSWER_META, copy) || matches(ACTIVE_CONTENT, copy)) {
            throw new ChatFailure("PROVIDER_RESPONSE");
        }
    }

    private static List<Pattern> patterns(String... expressions) {
        return java.util.Arrays.stream(expressions).map(Pattern::compile).toList();
    }

    private static boolean matches(List<Pattern> patterns, String value) {
        return patterns.stream().anyMatch(pattern -> pattern.matcher(value).find());
    }

    private static boolean unsafeCharacters(String value, boolean allowCarriageReturn) {
        for (int offset = 0; offset < value.length();) {
            char character = value.charAt(offset);
            if (Character.isSurrogate(character)
                    && !(Character.isHighSurrogate(character) && offset + 1 < value.length()
                        && Character.isLowSurrogate(value.charAt(offset + 1)))) {
                return true;
            }
            int codePoint = value.codePointAt(offset);
            if (Character.isISOControl(codePoint) && codePoint != '\n' && codePoint != '\t'
                    && !(allowCarriageReturn && codePoint == '\r')) {
                return true;
            }
            if (codePoint == 0x061c || codePoint == 0x200e || codePoint == 0x200f
                    || codePoint >= 0x202a && codePoint <= 0x202e
                    || codePoint >= 0x2066 && codePoint <= 0x2069) {
                return true;
            }
            offset += Character.charCount(codePoint);
        }
        return false;
    }

    private static String detectionCopy(String value) {
        // Fold only a private detection copy; stored questions, source and offsets stay intact.
        String normalized = Normalizer.normalize(value, Normalizer.Form.NFKC)
            .toUpperCase(Locale.ROOT).toLowerCase(Locale.ROOT);
        StringBuilder copy = new StringBuilder(normalized.length());
        boolean space = false;
        for (int offset = 0; offset < normalized.length();) {
            int codePoint = normalized.codePointAt(offset);
            offset += Character.charCount(codePoint);
            if (Character.getType(codePoint) == Character.FORMAT) {
                continue;
            }
            if (Character.isWhitespace(codePoint) || Character.isSpaceChar(codePoint)) {
                space = true;
            } else {
                if (space && !copy.isEmpty()) {
                    copy.append(' ');
                }
                copy.appendCodePoint(codePoint);
                space = false;
            }
        }
        return copy.toString();
    }
}
