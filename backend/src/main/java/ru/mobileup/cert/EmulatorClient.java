package ru.mobileup.cert;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.time.*;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;
import java.util.concurrent.*;

import static ru.mobileup.cert.Model.Snapshot;
import static ru.mobileup.cert.WorkQueue.Attempt;

@Component
class EmulatorClient {
    record Result(Snapshot snapshot, boolean absent, boolean permanent, String reason, Instant retryAfter) {
        static Result failure(boolean permanent, String reason, Instant retryAfter) {
            return new Result(null, false, permanent, reason, retryAfter);
        }
    }

    private final HttpClient http;
    private final URI base;
    private final String token;
    private final Duration timeout;

    EmulatorClient(@Value("${EMULATOR_URL}") URI base, @Value("${DELIVERY_TOKEN}") String token,
                   ExchangeSettings settings) {
        if (base.getHost() == null || base.getUserInfo() != null || !List.of("http", "https").contains(base.getScheme()))
            throw new IllegalArgumentException("Неверный адрес эмулятора");
        this.base = base;
        this.token = token;
        timeout = Duration.ofMillis(settings.timeoutMs());
        http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(timeout).followRedirects(HttpClient.Redirect.NEVER).build();
    }

    Result execute(Attempt a) {
        HttpRequest.Builder request = HttpRequest.newBuilder(base.resolve("/operations/" + a.job()))
                .timeout(timeout).header("Authorization", "Bearer " + token)
                .header("X-Attempt-Id", a.id().toString()).header("Accept", "application/json");
        if (!a.check()) {
            byte[] body = Input.JSON.writeValueAsBytes(Map.of("recipient", a.recipient(), "type", a.type()));
            request.header("Content-Type", "application/json").PUT(HttpRequest.BodyPublishers.ofByteArray(body));
        }
        CompletableFuture<HttpResponse<byte[]>> pending = http.sendAsync(request.build(), info -> new LimitedBody());
        try {
            return classify(a, pending.get(timeout.toMillis(), TimeUnit.MILLISECONDS));
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            return Result.failure(false, "Проверка прервана, исход неизвестен.", null);
        } catch (ExecutionException | TimeoutException ex) {
            if (ex.getCause() instanceof ApiError) return Result.failure(true, "Превышен размер ответа.", null);
            return Result.failure(false, "Источник недоступен или время ожидания истекло. Исход неизвестен.", null);
        } finally {
            pending.cancel(true);
        }
    }

    private Result classify(Attempt a, HttpResponse<byte[]> response) {
        int code = response.statusCode();
        if (code == 429 || code == 408 || code >= 500) {
            Instant earliest = response.headers().firstValue("Retry-After").map(EmulatorClient::retryAfter).orElse(null);
            return Result.failure(false, "Временная ошибка HTTP " + code + ".", earliest);
        }
        if (!(code == 200 || (a.check() ? code == 404 : code == 202)))
            return Result.failure(true, "Постоянная ошибка HTTP " + code + ".", null);
        try {
            JsonNode value = Input.parse(response.body());
            if (code == 404) {
                Input.fields(value, "code", "operationId");
                if ("NOT_FOUND".equals(Input.string(value, "code"))
                        && a.job().equals(Protocol.identify(value, "operationId")))
                    return new Result(null, true, false, null, null);
                throw ApiError.invalid();
            }
            Snapshot snapshot = Protocol.snapshot(value);
            if (!a.job().equals(snapshot.operationId())
                    || (!a.check() && (code == 202) != (snapshot.version() == 1))) throw ApiError.invalid();
            return new Result(snapshot, false, false, null, null);
        } catch (ApiError ex) {
            return Result.failure(true, "Ответ не соответствует протоколу или ID операции.", null);
        }
    }

    static Instant retryAfter(String header) {
        try {
            if (header.matches("[0-9]+")) {
                Instant now = Instant.now();
                long limit = 253402300799L - now.getEpochSecond();
                return now.plusSeconds(new java.math.BigInteger(header).min(java.math.BigInteger.valueOf(limit)).longValueExact());
            }
            return ZonedDateTime.parse(header, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant();
        } catch (DateTimeException | NumberFormatException ex) {
            return null;
        }
    }

    private static final class LimitedBody implements HttpResponse.BodySubscriber<byte[]> {
        private final HttpResponse.BodySubscriber<byte[]> body = HttpResponse.BodySubscribers.ofByteArray();
        private Flow.Subscription subscription;
        private int remaining = Input.MAX_BODY;
        public CompletionStage<byte[]> getBody() { return body.getBody(); }
        public void onSubscribe(Flow.Subscription s) { subscription = s; body.onSubscribe(s); }
        public void onNext(List<ByteBuffer> buffers) {
            for (ByteBuffer buffer : buffers) {
                remaining -= buffer.remaining();
                if (remaining < 0) {
                    subscription.cancel();
                    onError(ApiError.invalid());
                    return;
                }
            }
            body.onNext(buffers);
        }
        public void onError(Throwable t) { body.onError(t); }
        public void onComplete() { body.onComplete(); }
    }
}
