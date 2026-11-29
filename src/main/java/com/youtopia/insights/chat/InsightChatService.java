package com.youtopia.insights.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.youtopia.account.AccountProblem;
import com.youtopia.chat.*;
import com.youtopia.insights.*;
import com.youtopia.insights.ReviewInsights.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

@Service
public class InsightChatService {
    public record Answer(UUID requestId,InsightQuestion questionId,boolean replayed,String basis,long appId,int days,
        UUID snapshotId,String contextDigest,String summary,List<InsightChatProvider.Point> observations,
        List<InsightChatProvider.Point> interpretations,List<InsightChatProvider.Point> causeCandidates,
        List<InsightChatProvider.Point> recommendations,List<String> limitations,List<Evidence> evidence,List<Metric> metrics) {}
    private final ReviewInsightService insights;private final ChatBudget budget;private final InsightChatProvider provider;
    private final InsightChatSettings settings;private final ObjectMapper json;
    public InsightChatService(ReviewInsightService insights,ChatBudget budget,InsightChatProvider provider,InsightChatSettings settings,ObjectMapper json){
        this.insights=insights;this.budget=budget;this.provider=provider;this.settings=settings;this.json=json;
    }
    public String readiness(UUID owner){
        if(!settings.configured())return "MAINTENANCE";
        try(var lease=budget.open()){
            if(!lease.idle())return "MAINTENANCE";
            if(lease.exhausted())return "TOTAL_LIMIT";
            if(lease.rateLimited(owner))return "ADMIN_RATE_LIMIT";
            return "READY";
        }catch(AccountProblem error){return "BUSY";}catch(RuntimeException error){return "MAINTENANCE";}
    }
    public Answer answer(UUID owner,UUID request,long appId,int days,UUID snapshot,String digest,InsightQuestion question,String text){
        if(request==null||owner==null||snapshot==null||question==null||appId<1||appId>4294967295L||days!=7&&days!=30
            ||digest==null||!digest.matches("[0-9a-f]{64}"))throw new IllegalArgumentException("Invalid insight context");
        String questionText=question.input(text);
        if(!settings.configured())throw new ChatFailure("CONFIGURATION");
        View view=insights.view(appId,days,snapshot);
        if(!view.state().equals("READY")||view.counts()==null||view.counts().analyzed()<1||view.counts().labeled()<1||view.evidence().isEmpty())
            throw new AccountProblem(HttpStatus.SERVICE_UNAVAILABLE,"INSIGHT_DATA_NOT_READY","선택한 범위의 리뷰 분석 자료를 사용할 수 없습니다.");
        if(view.appId()!=appId||view.days()!=days||!snapshot.equals(view.snapshotId())||!digest.equals(view.contextDigest()))
            throw AccountProblem.conflict("INSIGHT_CONTEXT_CHANGED");
        var aspects=view.aspects().stream().sorted(Comparator.comparingInt(Aspect::uniqueReviews).reversed().thenComparing(Aspect::leafId)).limit(12).toList();
        var leaves=new HashSet<String>();aspects.forEach(a->leaves.add(a.leafId()));
        var metrics=view.metrics().stream().filter(m->!m.id().startsWith("aspect.")||leaves.stream().anyMatch(leaf->m.id().startsWith("aspect."+leaf+"."))).limit(64).toList();
        var context=new InsightChatProvider.Context(question,questionText,view,aspects,metrics,view.evidence().stream().limit(6).toList());
        OpenAiInsightChatProvider.validateInputBounds(context,json);
        String binding=binding(appId,days,snapshot,digest,question,questionText);
        try(var lease=budget.open()){
            // A context marker reuses the same global introduction+insight budget.
            var previous=lease.find(request,owner,ChatQuestion.JOINT_SIGNALS,binding);
            if(previous!=null){
                if(previous.state().equals("SUCCESS")){
                    try{var result=json.readValue(previous.answer(),InsightChatProvider.Result.class);OpenAiInsightChatProvider.validate(result,context);return response(request,question,true,context,result);}
                    catch(Exception error){throw new ChatFailure("BUDGET_STATE");}
                }
                if(previous.failure()!=null)throw new ChatFailure(previous.failure());
                throw AccountProblem.conflict("CHAT_REQUEST_IN_PROGRESS");
            }
            lease.reserve(request,owner,ChatQuestion.JOINT_SIGNALS,binding);
            InsightChatProvider.Result result;String encoded;
            try{
                result=provider.answer(context);OpenAiInsightChatProvider.validate(result,context);
                encoded=json.writeValueAsString(result);
                if(encoded.length()>8000||encoded.contains(settings.key))throw new ChatFailure("PROVIDER_RESPONSE");
            }catch(ChatFailure error){lease.finish(request,null,error);throw error;}
            catch(Exception error){var failure=new ChatFailure("PROVIDER_RESPONSE");lease.finish(request,null,failure);throw failure;}
            lease.finish(request,encoded,null);return response(request,question,false,context,result);
        }
    }
    private String binding(long appId,int days,UUID snapshot,String digest,InsightQuestion question,String text){
        try{
            var fields=new TreeMap<String,Object>();fields.put("purpose","REVIEW_INSIGHTS_V1");fields.put("appId",appId);fields.put("days",days);
            fields.put("snapshotId",snapshot.toString());fields.put("contextDigest",digest);fields.put("questionId",question.name());fields.put("textSha256",sha(text));
            return sha(json.writeValueAsString(fields));
        }catch(Exception error){throw new IllegalArgumentException("Invalid insight binding");}
    }
    private static String sha(String value)throws Exception{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));}
    private Answer response(UUID request,InsightQuestion question,boolean replay,InsightChatProvider.Context context,InsightChatProvider.Result result){
        var limits=new LinkedHashSet<String>(context.view().limitations());limits.addAll(result.limitations());
        limits.add("선택 기간은 스냅샷 관측 종료 시각 기준이며 현재 날짜 기준의 최신 기간과 다를 수 있습니다.");
        limits.add("원인 후보는 미확정 가설이며 개선안은 검토 제안입니다. 집계만으로 인과관계를 확정하지 않습니다.");
        limits.add("원문 발췌는 검증된 모델 판단 근거 구간이 아닙니다. 근거 ID 검사가 해석의 의미적 정확성까지 보장하지 않습니다.");
        limits.add("난이도는 이용자층·숙련도·선호에 따라 달라지는 체감 평가입니다. 플레이타임으로 숙련도를 추정하지 않습니다.");
        var view=context.view();return new Answer(request,question,replay,"GAME_REVIEW_SNAPSHOT",view.appId(),view.days(),view.snapshotId(),view.contextDigest(),
            result.summary(),result.observations(),result.interpretations(),result.causeCandidates(),result.recommendations(),List.copyOf(limits),context.evidence(),context.metrics());
    }
}
