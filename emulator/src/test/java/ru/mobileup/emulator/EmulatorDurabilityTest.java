package ru.mobileup.emulator;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CompletableFuture;
import java.util.function.BooleanSupplier;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.core.env.MapPropertySource;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import static org.junit.jupiter.api.Assertions.*;

@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class EmulatorDurabilityTest {
    private final String deliveryToken = UUID.randomUUID().toString();
    private final String callbackToken = UUID.randomUUID().toString();
    private final String adminToken = UUID.randomUUID().toString();
    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
    private final JsonMapper json = JsonMapper.builder().build();
    private final List<Received> callbacks = new CopyOnWriteArrayList<>();
    private final Map<UUID, Integer> callbackStatuses = new ConcurrentHashMap<>();
    private HttpServer callbackServer;
    private ConfigurableApplicationContext application;
    private JdbcTemplate db;
    private String base;

    @BeforeAll
    void setup() throws IOException {
        // An explicitly designated isolated PostgreSQL is required. Tests never
        // truncate/reset tables and always work with uniquely generated fixture IDs.
        String url = required("TEST_DB_URL");
        if (!url.startsWith("jdbc:postgresql://")) {
            throw new IllegalStateException("TEST_DB_URL must designate an isolated PostgreSQL database");
        }
        String database = URI.create(url.substring("jdbc:".length())).getPath();
        if (database == null || !database.matches("/certemu_test(?:_[a-zA-Z0-9_]+)?")) {
            throw new IllegalStateException("Use a separate certemu_test database for emulator tests");
        }
        required("TEST_DB_USERNAME");
        required("TEST_DB_PASSWORD");
        callbackServer = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        callbackServer.createContext("/internal/results", exchange -> {
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            UUID operationId = null;
            try {
                operationId = UUID.fromString(json.readTree(body).get("snapshot").get("operationId").stringValue());
            } catch (RuntimeException ignored) {
                // MALFORMED mode deliberately produces no parseable operation.
            }
            String attempt = exchange.getRequestHeaders().getFirst("X-Attempt-Id");
            boolean authorized = ("Bearer " + callbackToken).equals(
                    exchange.getRequestHeaders().getFirst("Authorization"));
            int status = operationId == null ? 204 : callbackStatuses.getOrDefault(operationId, 204);
            callbacks.add(new Received(operationId, body, UUID.fromString(attempt), authorized, Instant.now(), status));
            if (status == 429) {
                exchange.getResponseHeaders().set("Retry-After", "3");
            }
            exchange.sendResponseHeaders(status, -1);
            exchange.close();
        });
        callbackServer.start();
        start(true);
    }

    @AfterAll
    void shutdown() {
        if (application != null) {
            application.close();
        }
        if (callbackServer != null) {
            callbackServer.stop(0);
        }
    }

    @Test
    void concurrentPutAndIndependentIssuance() throws Exception {
        UUID id = UUID.randomUUID();
        String recipient = uniqueRecipient();
        String body = operation(recipient, "Участие");
        List<CompletableFuture<HttpResponse<String>>> requests = new ArrayList<>();
        for (int i = 0; i < 16; i++) {
            requests.add(client.sendAsync(request("PUT", "/operations/" + id, deliveryToken, body, 8),
                    HttpResponse.BodyHandlers.ofString()));
        }
        for (var future : requests) {
            int status = future.get().statusCode();
            assertTrue(status == 202 || status == 200, "HTTP " + status);
        }
        await(() -> certificates(id) == 1 && notifications(id, "DELIVERED") == 1);
        JsonNode finalSnapshot = tree(get(id));
        assertEquals("ISSUED", finalSnapshot.get("status").stringValue());
        assertEquals(2, finalSnapshot.get("version").asInt());
        assertEquals(200, put(id, body).statusCode());
        assertEquals(finalSnapshot, tree(put(id, body)));
        assertEquals(409, put(id, operation(recipient, "Обучение")).statusCode());
        assertEquals(1, certificates(id));
        assertEquals(16 + 3, db.queryForObject("""
                SELECT count(DISTINCT attempt_id) FROM requests WHERE operation_id = ? AND method = 'PUT'
                """, Integer.class, id));

        UUID identicalNewOperation = UUID.randomUUID();
        assertEquals(202, put(identicalNewOperation, body).statusCode());
        await(() -> certificates(identicalNewOperation) == 1);
        assertNotEquals(finalSnapshot.get("certificate").get("number").stringValue(),
                tree(get(identicalNewOperation)).get("certificate").get("number").stringValue());
    }

    @Test
    void restartsPreserveAcceptanceAndHeldNotification() throws Exception {
        UUID delayed = UUID.randomUUID();
        UUID held = UUID.randomUUID();
        String delayedRecipient = uniqueRecipient();
        String heldRecipient = uniqueRecipient();
        scenario(delayedRecipient, "DELAY_EXECUTION");
        scenario(heldRecipient, "HOLD_CALLBACK");
        assertEquals(202, put(delayed, operation(delayedRecipient, "Обучение")).statusCode());
        assertEquals(202, put(held, operation(heldRecipient, "Достижение")).statusCode());
        await(() -> certificates(held) == 1 && notifications(held, "PENDING") == 1);
        JsonNode heldFinal = tree(get(held));
        restart(true);
        assertEquals("ACCEPTED", tree(get(delayed)).get("status").stringValue());
        assertEquals(0, certificates(delayed));
        assertEquals(heldFinal, tree(get(held)));
        assertTrue(events(held).isEmpty());
        scenario(delayedRecipient, "NORMAL");
        scenario(heldRecipient, "NORMAL");
        await(() -> certificates(delayed) == 1 && notifications(delayed, "DELIVERED") == 1
                && notifications(held, "DELIVERED") == 1);
        assertEquals(heldFinal, tree(put(held, operation(heldRecipient, "Достижение"))));
    }

    @Test
    void lostResponseOccursAfterIssuanceAndRetryKeepsTheCertificate() throws Exception {
        UUID id = UUID.randomUUID();
        String recipient = uniqueRecipient();
        scenario(recipient, "LOSE_RESPONSE");
        String body = operation(recipient, "Участие");
        assertThrows(HttpTimeoutException.class, () ->
                client.send(request("PUT", "/operations/" + id, deliveryToken, body, 2),
                        HttpResponse.BodyHandlers.ofString()));
        assertEquals(1, certificates(id));
        JsonNode finalSnapshot = tree(get(id));
        assertEquals("ISSUED", finalSnapshot.get("status").stringValue());
        assertEquals(finalSnapshot, tree(put(id, body)));
        assertTrue(events(id).isEmpty());
        scenario(recipient, "NORMAL");
        await(() -> notifications(id, "DELIVERED") == 1);
        assertEquals(1, certificates(id));
    }

    @Test
    void callbackModesPreserveEventIdentityAndOrder() throws Exception {
        UUID duplicate = issueInMode("DUPLICATE");
        await(() -> notifications(duplicate, "DELIVERED") == 2);
        List<Received> copies = events(duplicate);
        assertEquals(2, copies.size());
        assertEquals(copies.get(0).body(), copies.get(1).body());
        assertNotEquals(copies.get(0).attempt(), copies.get(1).attempt());
        assertTrue(copies.stream().allMatch(Received::authorized));
        UUID reverse = issueInMode("REVERSE");
        await(() -> notifications(reverse, "DELIVERED") == 2);
        List<Received> reversed = events(reverse);
        assertEquals(2, json.readTree(reversed.get(0).body()).get("snapshot").get("version").asInt());
        assertEquals(1, json.readTree(reversed.get(1).body()).get("snapshot").get("version").asInt());
        assertNotEquals(json.readTree(reversed.get(0).body()).get("eventId"),
                json.readTree(reversed.get(1).body()).get("eventId"));

        int prior = callbacks.size();
        UUID malformed = issueInMode("MALFORMED");
        await(() -> notifications(malformed, "DELIVERED") == 2);
        List<Received> captured = List.copyOf(callbacks);
        List<Received> newEvents = captured.subList(prior, captured.size());
        int invalidIndex = -1;
        int validIndex = -1;
        for (int index = 0; index < newEvents.size(); index++) {
            Received event = newEvents.get(index);
            if ("{".equals(event.body())) {
                invalidIndex = index;
            }
            if (malformed.equals(event.operationId())) {
                validIndex = index;
            }
        }
        assertTrue(invalidIndex >= 0 && validIndex > invalidIndex);
    }

    @Test
    void callbackTemporaryFailureAndPermanentDiagnosticSurviveRestart() throws Exception {
        UUID id = UUID.randomUUID();
        callbackStatuses.put(id, 429);
        assertEquals(202, put(id, operation(uniqueRecipient(), "Участие")).statusCode());
        await(() -> events(id).size() >= 1 && db.queryForObject("""
                SELECT count(*) FROM notifications WHERE operation_id = ? AND last_http_status = 429
                """, Integer.class, id) == 1);
        Received failed = events(id).get(0);
        restart(true);
        callbackStatuses.remove(id);
        await(() -> notifications(id, "DELIVERED") == 1);
        List<Received> attempts = events(id);
        assertEquals(2, attempts.size());
        assertEquals(failed.body(), attempts.get(1).body());
        assertNotEquals(failed.attempt(), attempts.get(1).attempt());
        assertFalse(attempts.get(1).at().isBefore(failed.at().plusSeconds(3)));

        UUID forbidden = UUID.randomUUID();
        callbackStatuses.put(forbidden, 403);
        assertEquals(202, put(forbidden, operation(uniqueRecipient(), "Участие")).statusCode());
        await(() -> notifications(forbidden, "PERMANENT") == 1);
        restart(true);
        assertEquals("HTTP_403", db.queryForObject(
                "SELECT diagnostic FROM notifications WHERE operation_id = ?", String.class, forbidden));
        assertEquals(1, events(forbidden).size());
        assertEquals(1, certificates(forbidden));
    }

    @Test
    void expiredLeaseRecoversAndStaleCompletionCannotOverwriteResult() throws Exception {
        UUID id = UUID.randomUUID();
        String recipient = uniqueRecipient();
        scenario(recipient, "HOLD_CALLBACK");
        assertEquals(202, put(id, operation(recipient, "Обучение")).statusCode());
        await(() -> notifications(id, "PENDING") == 1);
        long notificationId = db.queryForObject("SELECT id FROM notifications WHERE operation_id = ?",
                Long.class, id);
        UUID expiredAttempt = UUID.randomUUID();
        // Reproduce the durable state just after a worker died with a leased notification.
        db.update("""
                UPDATE notifications SET attempts = 1, lease_id = ?,
                       lease_until = now() - interval '1 second', last_attempt_at = now()
                 WHERE id = ?
                """, expiredAttempt, notificationId);
        db.update("INSERT INTO notification_attempts(attempt_id, notification_id) VALUES (?, ?)",
                expiredAttempt, notificationId);
        restart(true);
        scenario(recipient, "NORMAL");
        await(() -> notifications(id, "DELIVERED") == 1);
        assertEquals(1, certificates(id));
        assertEquals(2, db.queryForObject(
                "SELECT count(*) FROM notification_attempts WHERE notification_id = ?", Integer.class,
                notificationId));
        assertNotEquals(expiredAttempt, events(id).get(0).attempt());

        // A delayed completion from the old lease may enter its audit record,
        // but cannot change the current, successfully delivered notification.
        application.getBean(NotificationStore.class).finish(
                new NotificationStore.Delivery(notificationId, expiredAttempt, "", 1),
                403, "HTTP_403", "PERMANENT", Instant.now());
        assertEquals(1, notifications(id, "DELIVERED"));
        assertEquals(0, notifications(id, "PERMANENT"));
    }

    @Test
    void errorsRejectionAndAuthorizationDoNotCreateUnintendedEffects() throws Exception {
        UUID blocked = UUID.randomUUID();
        String recipient = uniqueRecipient();
        String body = operation(recipient, "Участие");
        for (var scenario : Map.of("UNAVAILABLE", 503, "AUTH_ERROR", 403, "BAD_REQUEST", 400,
                "CONFLICT", 409, "RATE_LIMIT", 429).entrySet()) {
            scenario(recipient, scenario.getKey());
            var response = put(blocked, body);
            assertEquals(scenario.getValue().intValue(), response.statusCode());
            if (response.statusCode() == 429) {
                assertEquals("3", response.headers().firstValue("Retry-After").orElseThrow());
            }
            JsonNode missing = tree(get(blocked));
            assertEquals("NOT_FOUND", missing.get("code").stringValue());
            assertEquals(blocked.toString(), missing.get("operationId").stringValue());
        }
        scenario(recipient, "NORMAL");
        assertEquals(202, put(blocked, body).statusCode());
        await(() -> certificates(blocked) == 1);
        scenario(recipient, "MISSING");
        assertEquals(404, get(blocked).statusCode());
        assertEquals(1, certificates(blocked));
        scenario(recipient, "UNAVAILABLE");
        assertEquals(503, get(blocked).statusCode());
        scenario(recipient, "NORMAL");
        assertEquals(200, get(blocked).statusCode());

        UUID rejected = UUID.randomUUID();
        assertEquals(202, put(rejected, operation(uniqueRecipient(), "Архивный")).statusCode());
        await(() -> notifications(rejected, "DELIVERED") == 1);
        JsonNode rejection = tree(get(rejected));
        assertEquals("REJECTED", rejection.get("status").stringValue());
        assertFalse(rejection.get("rejection").stringValue().isBlank());
        assertTrue(rejection.get("certificate").isNull());
        assertEquals(0, certificates(rejected));

        UUID invalid = UUID.randomUUID();
        assertEquals(403, send("PUT", "/operations/" + invalid, callbackToken, body).statusCode());
        assertEquals(401, send("PUT", "/operations/" + invalid, null, body).statusCode());
        HttpRequest wrongMediaNoToken = HttpRequest.newBuilder(URI.create(base + "/operations/" + invalid))
                .header("Content-Type", "text/plain")
                .PUT(HttpRequest.BodyPublishers.ofString("invalid"))
                .build();
        assertEquals(401, client.send(wrongMediaNoToken, HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, put(invalid, "{\"recipient\":\"r\",\"type\":\"Участие\",\"owner\":\"x\"}").statusCode());
        assertEquals(400, put(invalid, "{\"recipient\":\"\",\"type\":\"Участие\"}").statusCode());
        assertEquals(400, put(invalid, "{\"recipient\":\"r\",\"recipient\":\"s\",\"type\":\"Участие\"}").statusCode());
        assertEquals(400, put(invalid, operation("x".repeat(65536), "Участие")).statusCode());
        String scenario = json.writeValueAsString(Map.of("recipient", recipient, "mode", "NORMAL"));
        assertEquals(403, send("PUT", "/admin/scenarios", deliveryToken, scenario).statusCode());
        assertEquals(403, send("PUT", "/admin/scenarios", callbackToken, scenario).statusCode());
        assertEquals(401, send("PUT", "/admin/scenarios", null, scenario).statusCode());
        restart(false);
        assertEquals(404, send("PUT", "/admin/scenarios", adminToken, scenario).statusCode());
        restart(true);
        assertEquals(0, db.queryForObject("SELECT count(*) FROM operations WHERE id = ?", Integer.class, invalid));
    }

    private void start(boolean testProfile) {
        SpringApplicationBuilder builder = new SpringApplicationBuilder(EmulatorApplication.class)
                .initializers(ctx -> ctx.getEnvironment().getPropertySources().addFirst(
                        new MapPropertySource("isolated-test", Map.of(
                        "server.port", "0",
                        "server.address", "127.0.0.1",
                        "spring.datasource.url", required("TEST_DB_URL"),
                        "spring.datasource.username", required("TEST_DB_USERNAME"),
                        "spring.datasource.password", required("TEST_DB_PASSWORD"),
                        "emulator.delivery-token", deliveryToken,
                        "emulator.callback-token", callbackToken,
                        "emulator.admin-token", adminToken,
                        "emulator.callback-url", "http://127.0.0.1:" + callbackServer.getAddress().getPort()
                                + "/internal/results"))));
        if (testProfile) {
            builder.profiles("test");
        }
        application = builder.run();
        db = application.getBean(JdbcTemplate.class);
        base = "http://127.0.0.1:" + application.getEnvironment().getRequiredProperty("local.server.port");
    }

    private void restart(boolean testProfile) {
        application.close();
        start(testProfile);
    }

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            throw new IllegalStateException(name + " is required for an isolated PostgreSQL integration test");
        }
        return value;
    }

    private UUID issueInMode(String mode) throws Exception {
        UUID id = UUID.randomUUID();
        String recipient = uniqueRecipient();
        scenario(recipient, mode);
        assertEquals(202, put(id, operation(recipient, "Участие")).statusCode());
        return id;
    }

    private static String uniqueRecipient() {
        return "Испытуемый " + UUID.randomUUID();
    }

    private String operation(String recipient, String type) {
        return json.writeValueAsString(Map.of("recipient", recipient, "type", type));
    }

    private void scenario(String recipient, String mode) throws Exception {
        String body = json.writeValueAsString(Map.of("recipient", recipient, "mode", mode));
        assertEquals(204, send("PUT", "/admin/scenarios", adminToken, body).statusCode());
    }

    private HttpResponse<String> put(UUID id, String body) throws Exception {
        return send("PUT", "/operations/" + id, deliveryToken, body);
    }

    private HttpResponse<String> get(UUID id) throws Exception {
        return send("GET", "/operations/" + id, deliveryToken, null);
    }

    private HttpResponse<String> send(String method, String path, String token, String body) throws Exception {
        return client.send(request(method, path, token, body, 8), HttpResponse.BodyHandlers.ofString());
    }

    private HttpRequest request(String method, String path, String token, String body, int seconds) {
        HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(base + path))
                .timeout(Duration.ofSeconds(seconds))
                .header("X-Attempt-Id", UUID.randomUUID().toString());
        if (token != null) {
            builder.header("Authorization", "Bearer " + token);
        }
        if (body != null) {
            builder.header("Content-Type", "application/json")
                    .method(method, HttpRequest.BodyPublishers.ofString(body));
        } else {
            builder.method(method, HttpRequest.BodyPublishers.noBody());
        }
        return builder.build();
    }

    private JsonNode tree(HttpResponse<String> response) {
        return json.readTree(response.body());
    }

    private List<Received> events(UUID id) {
        return callbacks.stream().filter(callback -> id.equals(callback.operationId())).toList();
    }

    private int certificates(UUID id) {
        return db.queryForObject("SELECT count(*) FROM certificates WHERE operation_id = ?", Integer.class, id);
    }

    private int notifications(UUID id, String state) {
        return db.queryForObject("SELECT count(*) FROM notifications WHERE operation_id = ? AND state = ?",
                Integer.class, id, state);
    }

    private void await(BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(15).toNanos();
        while (System.nanoTime() < deadline) {
            if (condition.getAsBoolean()) {
                return;
            }
            Thread.sleep(50);
        }
        assertTrue(condition.getAsBoolean(), "Timed out waiting for durable state");
    }

    private record Received(UUID operationId, String body, UUID attempt, boolean authorized,
                            Instant at, int status) {}
}
