package ru.mobileup.emulator;

import java.io.IOException;
import java.io.InputStream;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.Instant;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadLocalRandom;

import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.TransactionException;

@Component
class EmulatorWorkers {
    private static final Logger LOG = LoggerFactory.getLogger(EmulatorWorkers.class);
    private static final int PARALLEL_CALLBACKS = 8;
    private final OperationService operations;
    private final NotificationStore notifications;
    private final ServiceCredentials credentials;
    private final ExecutorService pool = Executors.newFixedThreadPool(PARALLEL_CALLBACKS);
    private final HttpClient http = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(2))
            .followRedirects(HttpClient.Redirect.NEVER)
            .version(HttpClient.Version.HTTP_1_1)
            .build();

    EmulatorWorkers(OperationService operations, NotificationStore notifications, ServiceCredentials credentials) {
        this.operations = operations;
        this.notifications = notifications;
        this.credentials = credentials;
    }

    @Scheduled(fixedDelay = 80)
    void issue() {
        try {
            operations.executeReady();
        } catch (DataAccessException | TransactionException ex) {
            LOG.warn("Выдача отложена: база данных недоступна");
        }
    }

    @Scheduled(fixedDelay = 80)
    void dispatch() {
        try {
            List<NotificationStore.Delivery> batch = notifications.claim(PARALLEL_CALLBACKS);
            CompletableFuture<?>[] work = batch.stream()
                    .map(delivery -> CompletableFuture.runAsync(() -> send(delivery), pool))
                    .toArray(CompletableFuture[]::new);
            CompletableFuture.allOf(work).join();
        } catch (DataAccessException | TransactionException ex) {
            LOG.warn("Доставка уведомлений отложена: база данных недоступна");
        }
    }

    private void send(NotificationStore.Delivery delivery) {
        HttpRequest request = HttpRequest.newBuilder(credentials.callbackUrl)
                .timeout(Duration.ofSeconds(2))
                .header("Authorization", "Bearer " + credentials.callback)
                .header("X-Attempt-Id", delivery.attemptId().toString())
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(delivery.body()))
                .build();
        try {
            HttpResponse<InputStream> response = http.send(request, HttpResponse.BodyHandlers.ofInputStream());
            // No callback body is needed. Close it without waiting for an unbounded body.
            response.body().close();
            int status = response.statusCode();
            if (status == 204) {
                finish(delivery, status, "HTTP_204", "DELIVERED", Instant.now());
            } else if (status == 429 || status >= 500 && status <= 599) {
                retry(delivery, status, "HTTP_" + status,
                        response.headers().firstValue("Retry-After").orElse(null));
            } else {
                finish(delivery, status, "HTTP_" + status, "PERMANENT", Instant.now());
            }
        } catch (IOException ex) {
            retry(delivery, null, "TRANSPORT", null);
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            // The durable lease expires if the process stops during an attempt.
        }
    }

    private void retry(NotificationStore.Delivery delivery, Integer status, String diagnostic, String retryAfter) {
        Instant now = Instant.now();
        long base = Math.min(60, 1L << Math.min(6, delivery.attemptNumber()));
        long millis = Math.min(60000, (long) (base * 1000 * ThreadLocalRandom.current().nextDouble(0.9, 1.1)));
        Instant next = now.plusMillis(millis);
        Instant minimum = retryAfter(retryAfter, now);
        if (minimum.isAfter(next)) {
            next = minimum;
        }
        finish(delivery, status, diagnostic, "PENDING", next);
    }

    private static Instant retryAfter(String raw, Instant now) {
        if (raw == null) {
            return now;
        }
        try {
            if (raw.matches("[0-9]{1,10}")) {
                return now.plusSeconds(Long.parseLong(raw));
            }
            return ZonedDateTime.parse(raw, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant();
        } catch (DateTimeParseException ex) {
            return now;
        }
    }

    private void finish(NotificationStore.Delivery delivery, Integer status, String diagnostic,
                        String state, Instant next) {
        try {
            notifications.finish(delivery, status, diagnostic, state, next);
        } catch (DataAccessException | TransactionException ex) {
            LOG.warn("Результат попытки доставки не сохранён, уведомление будет повторено");
        }
    }

    @PreDestroy
    void shutdown() {
        pool.shutdownNow();
    }
}
