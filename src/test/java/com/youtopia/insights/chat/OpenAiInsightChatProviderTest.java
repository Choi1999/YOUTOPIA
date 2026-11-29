package com.youtopia.insights.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import com.youtopia.chat.ChatFailure;
import java.net.*;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class OpenAiInsightChatProviderTest {
    private final ObjectMapper json=new ObjectMapper().findAndRegisterModules();
    private byte[] response(String text)throws Exception{return json.writeValueAsBytes(Map.of("status","completed","output",List.of(Map.of("type","message","role","assistant","content",List.of(Map.of("type","output_text","text",text))))));}
    @Test void actualLoopbackRequestHasBoundedServerContextAndStrictSchemaWithoutToolsOrHistory()throws Exception {
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);var calls=new AtomicInteger();
        server.createContext("/v1/responses",exchange->{try{
            calls.incrementAndGet();var request=json.readTree(exchange.getRequestBody());assertThat(request.path("model").asText()).isEqualTo("gpt-6-luna");assertThat(request.path("max_output_tokens").asInt()).isEqualTo(1200);
            assertThat(request.at("/reasoning/effort").asText()).isEqualTo("none");assertThat(request.path("store").asBoolean()).isFalse();assertThat(request.path("stream").asBoolean()).isFalse();
            assertThat(request.at("/text/format/type").asText()).isEqualTo("json_schema");assertThat(request.at("/text/format/strict").asBoolean()).isTrue();assertThat(request.at("/text/format/schema/additionalProperties").asBoolean()).isFalse();
            assertThat(request.has("tools")||request.has("messages")||request.has("previous_response_id")).isFalse();
            var input=json.readTree(request.path("input").asText());assertThat(input.path("snapshotId").asText()).isEqualTo(InsightChatFixtures.SNAPSHOT.toString());assertThat(input.has("aspects")).isFalse();assertThat(input.path("metrics").toString()).doesNotContain("aspect.");assertThat(input.path("sourceReviewExcerpts").toString()).doesNotContain("labels", "SOUND.MUSIC_BGM");assertThat(input.path("sources")).hasSize(2);assertThat(input.path("retrievalMode").asText()).isEqualTo("REPRESENTATIVE_SAMPLE");assertThat(input.path("sourceReviewExcerpts")).hasSize(1);assertThat(input.path("periodBasis").asText()).contains("not necessarily the current date");
            assertThat(request.path("instructions").asText()).contains("미확정 원인", "숫자", "숙련도", "명령");
            byte[] body=response(json.writeValueAsString(InsightChatFixtures.result()));exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);exchange.close();
        }catch(Exception error){throw new RuntimeException(error);}});server.start();
        try{var provider=new OpenAiInsightChatProvider(InsightChatFixtures.settings(),json,HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NEVER).build(),URI.create("http://127.0.0.1:"+server.getAddress().getPort()+"/v1/responses"));
            assertThat(provider.answer(InsightChatFixtures.context())).isEqualTo(InsightChatFixtures.result());assertThat(calls.get()).isEqualTo(1);
        }finally{server.stop(0);}
    }
    @ParameterizedTest @ValueSource(ints={301,400,401,402,403,429,500})
    void statusErrorsNeverLeakRawBodiesOrRetry(int status)throws Exception {
        HttpClient client=mock(HttpClient.class);HttpResponse<byte[]> response=mock(HttpResponse.class);when(response.statusCode()).thenReturn(status);when(response.body()).thenReturn(("{\"error\":{\"message\":\""+InsightChatFixtures.KEY+"\"}}").getBytes(StandardCharsets.UTF_8));when(client.send(any(),any(HttpResponse.BodyHandler.class))).thenReturn(response);
        assertThatThrownBy(()->new OpenAiInsightChatProvider(InsightChatFixtures.settings(),json,client,URI.create("https://api.openai.com/v1/responses")).answer(InsightChatFixtures.context())).isInstanceOf(ChatFailure.class).hasMessageNotContaining(InsightChatFixtures.KEY);
        verify(client,times(1)).send(any(),any(HttpResponse.BodyHandler.class));
    }
    @Test void malformedIncompleteRefusedInventedEvidenceAndSecretEchoAreFailures()throws Exception {
        var invented=InsightChatFixtures.result();invented=new InsightChatProvider.Result(invented.summary(),List.of(new InsightChatProvider.Point("합성 설명",List.of("fabricated"),List.of())),List.of(),List.of(),List.of(),List.of());
        for(byte[] body:List.of("not-json".getBytes(),"{\"status\":\"incomplete\",\"output\":[]}".getBytes(),response(json.writeValueAsString(invented)),response(InsightChatFixtures.KEY),response("{\"summary\":\"거절\"}"))){
            HttpClient client=mock(HttpClient.class);HttpResponse<byte[]> response=mock(HttpResponse.class);when(response.statusCode()).thenReturn(200);when(response.body()).thenReturn(body);when(client.send(any(),any(HttpResponse.BodyHandler.class))).thenReturn(response);
            assertThatThrownBy(()->new OpenAiInsightChatProvider(InsightChatFixtures.settings(),json,client,URI.create("https://api.openai.com/v1/responses")).answer(InsightChatFixtures.context())).isInstanceOf(ChatFailure.class).hasMessageNotContaining(InsightChatFixtures.KEY);
        }
    }
    @Test void predictedAspectMetricsCannotReachTransportEvenIfInjectedByCaller(){
        var prepared=InsightChatFixtures.prepared();var bad=new com.youtopia.insights.InsightContext.Prepared(prepared.appId(),prepared.days(),prepared.snapshotId(),prepared.contextDigest(),prepared.answerContextDigest(),
            prepared.questionId(),prepared.questionText(),prepared.retrievalPolicy(),prepared.retrievalMode(),true,InsightChatFixtures.view().metrics(),prepared.evidence(),prepared.sources(),prepared.limitations());
        var client=mock(HttpClient.class);var provider=new OpenAiInsightChatProvider(InsightChatFixtures.settings(),json,client,URI.create("https://api.openai.com/v1/responses"));
        assertThatThrownBy(()->provider.answer(new InsightChatProvider.Context(InsightQuestion.SUMMARY,InsightQuestion.SUMMARY.text,InsightChatFixtures.view(),bad))).isInstanceOf(ChatFailure.class);
        verifyNoInteractions(client);
    }
    @Test void oversizedActualHttpBodyIsBoundedAndNeverRetried()throws Exception {
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);var calls=new AtomicInteger();
        server.createContext("/v1/responses",exchange->{calls.incrementAndGet();byte[] body=new byte[131073];Arrays.fill(body,(byte)'x');exchange.sendResponseHeaders(200,body.length);try{exchange.getResponseBody().write(body);}finally{exchange.close();}});server.start();
        try{var provider=new OpenAiInsightChatProvider(InsightChatFixtures.settings(),json,HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NEVER).build(),URI.create("http://127.0.0.1:"+server.getAddress().getPort()+"/v1/responses"));
            assertThatThrownBy(()->provider.answer(InsightChatFixtures.context())).isInstanceOf(ChatFailure.class).hasMessageNotContaining(InsightChatFixtures.KEY);assertThat(calls.get()).isEqualTo(1);
        }finally{server.stop(0);}
    }
    @Test void timeoutHasOneAttemptAndAmbiguousSafeCategory()throws Exception {
        HttpClient client=mock(HttpClient.class);when(client.send(any(),any(HttpResponse.BodyHandler.class))).thenThrow(new HttpTimeoutException(InsightChatFixtures.KEY));
        var failure=catchThrowableOfType(()->new OpenAiInsightChatProvider(InsightChatFixtures.settings(),json,client,URI.create("https://api.openai.com/v1/responses")).answer(InsightChatFixtures.context()),ChatFailure.class);
        assertThat(failure.category).isEqualTo("PROVIDER_TIMEOUT");assertThat(failure.ambiguous()).isTrue();verify(client,times(1)).send(any(),any(HttpResponse.BodyHandler.class));
    }
}
