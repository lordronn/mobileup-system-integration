package ru.mobileup.cert;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.JsonNode;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentLinkedQueue;

import static org.assertj.core.api.Assertions.*;
import static ru.mobileup.cert.Model.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = "exchange.enabled=false")
class BackendTest {
    private static final String SCHEMA = "test_" + random().replace("-", "");
    private static final String PASSWORD = random(), CALLBACK = random(), DELIVERY = random();
    private static final HttpClient HTTP = HttpClient.newHttpClient();
    private static final Queue<String> requests = new ConcurrentLinkedQueue<>();
    private record Reply(int status, Object body, String retryAfter) {}
    private static final Queue<Reply> replies = new ConcurrentLinkedQueue<>();
    private static HttpServer emulator;
    @Autowired JdbcTemplate db;
    @Autowired Registry registry;
    @Autowired WorkQueue queue;
    @Autowired Results results;
    @Autowired EmulatorClient client;
    @Autowired Problems problems;
    @Autowired TransactionTemplate transaction;
    @Autowired ExchangeSettings settings;
    @LocalServerPort int port;
    String owner, other, operator;

    private static String random() { return UUID.randomUUID().toString(); }

    @DynamicPropertySource
    static void configure(DynamicPropertyRegistry config) throws IOException {
        String url = System.getenv("TEST_DB_URL");
        if (url == null || !url.matches("jdbc:postgresql://127[.]0[.]0[.]1:[0-9]+/cert_be_test")
                || !"cert_be_test".equals(System.getenv("TEST_DB_USERNAME"))
                || System.getenv("TEST_DB_PASSWORD") == null)
            throw new IllegalStateException("Нужна изолированная локальная cert_be_test с TEST_DB_URL, TEST_DB_USERNAME и TEST_DB_PASSWORD");
        config.add("spring.datasource.url", () -> url + "?currentSchema=" + SCHEMA);
        config.add("spring.datasource.username", () -> System.getenv("TEST_DB_USERNAME"));
        config.add("spring.datasource.password", () -> System.getenv("TEST_DB_PASSWORD"));
        config.add("spring.flyway.default-schema", () -> SCHEMA);
        config.add("DEMO_PASSWORD", () -> PASSWORD);
        config.add("CALLBACK_TOKEN", () -> CALLBACK);
        config.add("DELIVERY_TOKEN", () -> DELIVERY);
        emulator = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        emulator.createContext("/operations/", exchange -> {
            String key = exchange.getRequestURI().getPath().substring("/operations/".length());
            String token = exchange.getRequestHeaders().getFirst("Authorization");
            if (!("Bearer " + DELIVERY).equals(token)) {
                exchange.sendResponseHeaders(401, -1);
                exchange.close();
                return;
            }
            requests.add(exchange.getRequestMethod() + " " + key + " " + exchange.getRequestHeaders().getFirst("X-Attempt-Id"));
            Reply reply = replies.poll();
            if (reply == null) reply = new Reply(200, issued(key, "N-1"), null);
            if (reply.retryAfter() != null) exchange.getResponseHeaders().set("Retry-After", reply.retryAfter());
            byte[] bytes = reply.body() instanceof byte[] raw ? raw : Input.JSON.writeValueAsBytes(reply.body());
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(reply.status(), bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        emulator.start();
        config.add("EMULATOR_URL", () -> "http://127.0.0.1:" + emulator.getAddress().getPort());
    }

    @AfterAll
    static void shutdown() { if (emulator != null) emulator.stop(0); }

    @BeforeEach
    void prepare() {
        assertThat(db.queryForObject("select current_schema()", String.class)).isEqualTo(SCHEMA);
        db.execute("truncate history,events,problems,work,jobs");
        requests.clear();
        replies.clear();
        owner = login("user01");
        other = login("user02");
        operator = login("operator01");
    }

    record Response(int status, JsonNode data) {
        JsonNode expect(int expected) {
            assertThat(status).as("Ответ %s", data).isEqualTo(expected);
            return data;
        }
    }

    Response call(String method, String path, String token, Object content) {
        byte[] bytes = content instanceof byte[] b ? b : Input.JSON.writeValueAsBytes(content);
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .header("Content-Type", "application/json").header("X-Attempt-Id", random());
        if (token != null) request.header("Authorization", "Bearer " + token);
        request.method(method, content == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofByteArray(bytes));
        HttpResponse<byte[]> response = HTTP.sendAsync(request.build(), HttpResponse.BodyHandlers.ofByteArray()).join();
        return new Response(response.statusCode(), response.body().length == 0 ? null : Input.JSON.readTree(response.body()));
    }

    JsonNode get(String path, String token) { return call("GET", "/api" + path, token, null).expect(200); }
    Response post(String path, String token, Object body) { return call("POST", "/api" + path, token, body); }

    String login(String username) {
        return post("/session", null, Map.of("username", username, "password", PASSWORD))
                .expect(200).get("token").stringValue();
    }

    Map<String,Object> command(String key) {
        return new HashMap<>(Map.of("requestId", key, "recipient", "  Школа  ", "type", "Участие"));
    }

    String create() { return post("/jobs", owner, command(random())).expect(201).get("id").stringValue(); }

    static Snapshot issued(String id, String number) {
        return new Snapshot(UUID.fromString(id), "Школа", "Участие", 2, Status.ISSUED,
                new Certificate(number, Instant.parse("2026-12-23T14:36:08.123456Z")), null);
    }

    static Snapshot accepted(String id) {
        return new Snapshot(UUID.fromString(id), "Школа", "Участие", 1, Status.ACCEPTED, null, null);
    }

    void callback(String event, Object snapshot) {
        call("POST", "/internal/results", CALLBACK, Map.of("eventId", event, "snapshot", snapshot)).expect(204);
    }

    private void issueAt(String id, Instant at) {
        callback(random(), new Snapshot(UUID.fromString(id), "Школа", "Участие", 2, Status.ISSUED,
                new Certificate("N-" + id, at), null));
    }

    private int count(String range) {
        return get("/report?" + range, owner).get("total").intValue();
    }

    @Test
    void reportBoundariesDoNotRoundToMicroseconds() {
        Instant issued = Instant.parse("2026-12-23T20:55:17.347918Z");
        issueAt(create(), issued);
        assertThat(count("from=2026-12-23T20:55:17.3479181Z")).isZero();
        assertThat(count("to=2026-12-23T20:55:17.3479181Z")).isOne();
        assertThat(count("from=" + issued.plusNanos(1))).isZero();
        assertThat(count("to=" + issued.plusNanos(1))).isOne();
        assertThat(count("from=" + issued.minusNanos(1))).isOne();
        assertThat(count("to=" + issued.minusNanos(1))).isZero();
        String same = "2026-12-23T23:55:17.347918000%2B03:00";
        assertThat(count("from=" + same)).isOne();
        assertThat(count("to=" + same)).isZero();
    }

    @Test
    void reportRequiresFourDigitYearAfterUtcNormalization() {
        call("GET", "/api/report?to=9999-12-31T23:59:59-02:00", owner, null).expect(400);
        call("GET", "/api/report?from=0001-01-01T00:00:00%2B02:00", owner, null).expect(400);
        issueAt(create(), Instant.parse("2026-12-23T20:55:17Z"));
        assertThat(count("from=0001-01-01T02:00:00%2B02:00&to=9999-12-31T21:59:59-02:00")).isOne();
    }

    @Test
    void reportOrdersAndPagesByExactExternalNanoseconds() {
        Instant second = Instant.parse("2026-12-23T20:55:17Z");
        String first = create(), last = create();
        // Enforce the opposite UUID tie-break order for the same PG microsecond.
        if (first.compareTo(last) > 0) {
            String swap = first;
            first = last;
            last = swap;
        }
        issueAt(first, second);
        issueAt(last, second.plusNanos(1));
        assertThat(get("/report?size=1", owner).get("items").get(0).get("id").stringValue()).isEqualTo(last);
        assertThat(get("/report?size=1&page=1", owner).get("items").get(0).get("id").stringValue()).isEqualTo(first);
        assertThat(count("from=" + second + "&to=" + second.plusNanos(1))).isOne();
        assertThat(count("from=" + second.plusNanos(1) + "&to=" + second.plusNanos(2))).isOne();
        issueAt(create(), second.minusNanos(1));
        assertThat(count("to=" + second)).isOne();
        assertThat(count("from=2026-12-23T20:55:17.000000000Z")).isEqualTo(2);
    }

    @Test
    void automaticCheckLeavesRoomForResponseAndPolling() {
        String job = create();
        callback(random(), accepted(job));
        WorkQueue.Attempt attempt = check(job);
        replies.add(new Reply(200, accepted(job), null));
        results.finish(attempt, client.execute(attempt));
        double plannedSeconds = db.queryForObject("""
                select extract(epoch from (w.due_at-j.checked_at))
                from work w join jobs j on w.job_id=j.id where w.action='GET'
                """, Double.class);
        assertThat(plannedSeconds).isPositive().isLessThan(30.0);
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
    }

    @Test
    void concurrentIntentAndOwner() {
        Map<String,Object> input = command(random());
        var races = new ArrayList<CompletableFuture<Response>>();
        for (int i=0; i<8; i++) races.add(CompletableFuture.supplyAsync(() -> post("/jobs", owner, input)));
        List<Response> responses = races.stream().map(CompletableFuture::join).toList();
        assertThat(responses.stream().filter(r -> r.status() == 201)).hasSize(1);
        assertThat(responses.stream().filter(r -> r.status() == 200)).hasSize(7);
        assertThat(responses.stream().map(r -> r.data().get("id")).distinct()).hasSize(1);
        assertThat(db.queryForObject("select count(*) from jobs join work on job_id=id", Integer.class)).isOne();
        String id = responses.get(0).data().get("id").stringValue();
        input.put("recipient","Школа");
        post("/jobs", owner, input).expect(200);
        input.put("type","Архивный");
        post("/jobs", owner, input).expect(409);
        post("/jobs", other, input).expect(201);
        call("GET", "/api/jobs/" + id, other, null).expect(404);
        assertThat(get("/jobs?q=" + id, other).get("total").intValue()).isZero();
        assertThat(get("/ops/jobs?status=QUEUED", operator).get("total").intValue()).isEqualTo(2);
    }
    @Test
    void permissionsInputAndRollback() {
        get("/health", null);
        post("/jobs", null, command(random())).expect(401);
        post("/jobs", operator, command(random())).expect(403);
        call("GET", "/api/ops/jobs", owner, null).expect(403);
        call("GET", "/api/report", operator, null).expect(403);
        call("GET", "/api/jobs?owner=user02", owner, null).expect(400);
        call("GET", "/api/jobs?page=-1", owner, null).expect(400);
        post("/jobs", owner, new byte[65537]).expect(400);
        for (String value : List.of("", "  ", "A\u0000B", " ", "😀".repeat(121))) {
            Map<String,Object> input = command(random());
            input.put("recipient", value);
            post("/jobs", owner, input).expect(400);
        }
        Map<String,Object> command = command(random());
        command.put("role", "OPERATOR");
        post("/jobs", owner, command).expect(400);
        command.remove("role");
        command.put("recipient", "😀".repeat(120));
        command.put("type", "Я".repeat(64));
        db.execute("alter table work add constraint test_failure check (false)");
        try {
            post("/jobs", owner, command).expect(503);
            assertThat(get("/jobs", owner).get("total").intValue()).isZero();
        } finally {
            db.execute("alter table work drop constraint test_failure");
        }
        String id = post("/jobs", owner, command).expect(201).get("id").stringValue();
        call("POST", "/internal/results", owner, Map.of("eventId", random(), "snapshot", issued(id, "X"))).expect(401);
        assertThat(db.queryForObject("select count(*) from events", Integer.class)).isZero();
        call("DELETE","/api/session", owner, null).expect(204);
        call("GET","/api/session", owner, null).expect(401);
    }

    @Test
    void reportAndOutOfOrderSnapshots() {
        String key = create();
        String event = random();
        callback(event, issued(key, "A-1"));
        callback(event, issued(key, "A-1"));
        callback(random(), accepted(key));
        callback(random(), issued(key, "A-1"));
        assertThat(get("/report?q=A-1", other).get("total").intValue()).isZero();
        assertThat(get("/report?to=2026-12-23T14:36:08.123456Z", owner).get("total").intValue()).isZero();
        assertThat(get("/report?from=2026-12-23T14:36:08.123456Z", owner).get("total").intValue()).isOne();
        JsonNode card = get("/jobs/" + key, owner);
        assertThat(card.get("history").size()).isEqualTo(2);
        assertThat(card.get("history").get(1).get("attemptId").isNull()).isTrue();
        assertThat(card.get("history").get(1).get("eventId").isNull()).isTrue();
        assertThat(get("/ops/jobs/" + key, operator).get("problems").size()).isZero();
        callback(event, issued(key, "A-2"));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
        assertThat(get("/jobs/" + key, owner).get("job").get("certificate").get("number").stringValue()).isEqualTo("A-1");
        post("/ops/jobs/" + key + "/retry", operator, Map.of()).expect(409);
    }

    @Test
    void sharedEventAcrossOperationsAppliesOnlyOnce() {
        String a = create(), b = create(), event = random();
        CompletableFuture.allOf(CompletableFuture.runAsync(() -> callback(event, issued(a, "A-1"))),
                CompletableFuture.runAsync(() -> callback(event, issued(b, "B-1")))).join();
        assertThat(get("/report", owner).get("total").intValue()).isOne();
        JsonNode list = get("/ops/problems", operator);
        assertThat(list.get("total").intValue()).isOne();
        assertThat(list.get("items").get(0).get("kind").stringValue()).isEqualTo("CONFLICT");
        assertThat(db.queryForObject("select count(*) from events", Integer.class)).isOne();
    }

    @Test
    void rejectedParentIsImmutableAndOwned() {
        String id = create();
        Map<String, Object> input = command(random());
        input.put("parentId", id);
        post("/jobs", owner, input).expect(409);
        callback(random(), new Snapshot(UUID.fromString(id), "Школа", "Участие", 2, Status.REJECTED, null, "Не поддерживается"));
        post("/jobs", other, input).expect(404);
        String child = post("/jobs", owner, input).expect(201).get("id").stringValue();
        assertThat(get("/jobs/" + id, owner).get("childIds").get(0).stringValue()).isEqualTo(child);
        input.remove("parentId");
        post("/jobs", owner, input).expect(409);
        post("/ops/jobs/" + id + "/retry", operator, Map.of()).expect(409);
        assertThat(get("/report", owner).get("total").intValue()).isZero();
    }
    @Test
    void incidentRequiresOperatorCommentAndVersion() {
        call("POST", "/internal/results", CALLBACK, new byte[]{'{'}).expect(204);
        JsonNode item = get("/ops/problems", operator).get("items").get(0);
        String path = "/ops/problems/" + item.get("id").stringValue();
        assertThat(item.get("canClose").booleanValue()).isTrue();
        assertThat(get(path, operator).get("exchange").isNull()).isTrue();
        post(path + "/close", owner, Map.of("version",1,"comment","Разобрано")).expect(403);
        post(path + "/close", operator, Map.of("version",1,"comment"," ")).expect(400);
        post(path + "/close", operator, Map.of("version",1,"comment","Разобрано")).expect(200);
        post(path + "/close", operator, Map.of("version",1,"comment","Разобрано")).expect(409);
        assertThat(get(path, operator).get("history").size()).isEqualTo(2);
        assertThat(get("/jobs", owner).get("total").intValue()).isZero();
    }

    private static EmulatorClient.Result found(Snapshot value) {
        return new EmulatorClient.Result(value, false, false, null, null);
    }

    private WorkQueue.Attempt check(String job) {
        post("/ops/jobs/" + job + "/reconcile", operator, Map.of()).expect(202);
        WorkQueue.Attempt a = queue.claim();
        assertThat(a.check()).isTrue();
        return a;
    }

    @Test
    void onlyNewAuthoritativeCheckClearsDiscrepancy() {
        String job = create();
        callback(random(), issued(job,"A-1"));
        WorkQueue.Attempt early = check(job);
        callback(random(), issued(job,"A-2"));
        results.finish(early, found(issued(job,"A-1")));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
        callback(random(), issued(job,"A-1"));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
        results.finish(check(job), found(issued(job,"A-1")));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
        results.finish(check(job), new EmulatorClient.Result(null, true, false, null, null));
        JsonNode data = get("/ops/jobs/" + job, operator);
        assertThat(data.get("checkOutcome").stringValue()).isEqualTo("NOT_FOUND");
        assertThat(data.get("canRetry").booleanValue()).isFalse();
        results.finish(check(job), EmulatorClient.Result.failure(false, "Таймаут", null));
        JsonNode unavailable = get("/ops/jobs/" + job, operator);
        assertThat(unavailable.get("checkOutcome").stringValue()).isEqualTo("UNKNOWN");
        assertThat(unavailable.get("externalObservedAt")).isEqualTo(data.get("externalObservedAt"));
        assertThat(unavailable.get("external")).isEqualTo(data.get("external"));
    }

    @Test
    void expiredLeaseAndLateResponseDoNotOverwriteFinal() {
        String job = create();
        WorkQueue.Attempt first = queue.claim();
        assertThat(queue.claim()).isNull();
        db.update("update work set due_at=now()-interval '1 minute'");
        WorkQueue.Attempt second = queue.claim();
        assertThat(second.id()).isNotEqualTo(first.id());
        results.finish(first, found(accepted(job)));
        assertThat(get("/jobs/" + job, owner).get("job").get("status").stringValue()).isEqualTo("QUEUED");
        callback(random(), issued(job,"A-1"));
        results.finish(second, found(accepted(job)));
        assertThat(get("/report", owner).get("total").intValue()).isOne();
        assertThat(queue.claim()).isNull();
    }

    @Test
    void permanentErrorSurvivesManualFailureUntilSuccessfulHttp() {
        String job = create();
        results.finish(queue.claim(), EmulatorClient.Result.failure(true,"HTTP 403", null));
        assertThat(queue.claim()).isNull();
        post("/ops/jobs/" + job + "/retry", operator, Map.of()).expect(202);
        results.finish(queue.claim(), EmulatorClient.Result.failure(false,"Таймаут", null));
        assertThat(queue.claim()).isNull();
        post("/ops/jobs/" + job + "/retry", operator, Map.of()).expect(202);
        WorkQueue.Attempt sent = queue.claim();
        results.finish(sent, client.execute(sent));
        assertThat(requests).containsExactly("PUT " + job + " " + sent.id());
        assertThat(get("/report", owner).get("total").intValue()).isOne();
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
    }

    @Test
    void deferKeepsIdentityAndDeadlineOnRepeatAndResolvesEarly() {
        String job = create();
        for (int i=0; i<3; i++) {
            db.update("update work set due_at=now()");
            results.finish(queue.claim(), EmulatorClient.Result.failure(false, "HTTP 503", Instant.now().plusSeconds(91)));
        }
        post("/ops/jobs/" + job + "/retry", operator, Map.of()).expect(202);
        assertThat(queue.claim()).isNull();
        assertThat(Input.time(get("/ops/jobs/" + job, operator).get("nextAttemptAt").stringValue()))
                .isAfter(Instant.now().plusSeconds(85));
        JsonNode item = get("/ops/problems", operator).get("items").get(0);
        String path = "/ops/problems/" + item.get("id").stringValue() + "/defer";
        var defer = Map.of("version",1,"reason","Позже","until",Instant.now().plusSeconds(80));
        JsonNode saved = post(path, operator, defer).expect(200);
        post(path, operator, defer).expect(409);
        db.update("update work set due_at=now()");
        results.finish(queue.claim(), EmulatorClient.Result.failure(false,"HTTP 503",null));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
        JsonNode deferred = get("/ops/problems?state=DEFERRED", operator).get("items").get(0);
        assertThat(deferred.get("id")).isEqualTo(item.get("id"));
        assertThat(deferred.get("deferUntil")).isEqualTo(saved.get("deferUntil"));
        db.update("update problems set defer_until=now()-interval '1 second'");
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
        problems.expire();
        post(path, operator, Map.of("version",3,"reason","Позже","until",Instant.now().plusSeconds(60))).expect(200);
        callback(random(), accepted(job));
        assertThat(get("/ops/problems?state=RESOLVED", operator).get("total").intValue()).isOne();
        assertThat(get("/report", owner).get("total").intValue()).isZero();
    }

    @Test
    void notFoundBeforeAcceptanceReleasesDeliveryButRetainsConflictUntilFound() {
        String job = create();
        callback(random(), Map.of("operationId", job, "version", 9, "status", "ISSUED"));
        assertThat(get("/ops/jobs/" + job, operator).get("canRetry").booleanValue()).isFalse();
        results.finish(check(job), new EmulatorClient.Result(null,true,false,null,null));
        assertThat(get("/ops/jobs/" + job, operator).get("canRetry").booleanValue()).isTrue();
        WorkQueue.Attempt resumed = queue.claim();
        assertThat(resumed.action()).isEqualTo("PUT");
        results.finish(resumed, found(issued(job,"A-1")));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
        results.finish(check(job), found(issued(job,"A-1")));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
    }

    @Test
    void retryOfUnknownOperationBelongsToSameIncident() {
        Snapshot unknown = issued(random(), "N-2");
        String event = random();
        callback(event, unknown);
        callback(event, unknown);
        JsonNode list = get("/ops/problems", operator);
        assertThat(list.get("total").intValue()).isOne();
        String path = "/ops/problems/" + list.get("items").get(0).get("id").stringValue();
        assertThat(get(path, operator).get("history").size()).isEqualTo(2);
    }

    @Test
    void replayOfInvalidVersionDoesNotReopenReconciledConflict() {
        String job = create(), event = random();
        callback(random(), issued(job, "A-1"));
        byte[] invalid = Input.JSON.writeValueAsBytes(Map.of("eventId", event,
                "snapshot", Map.of("operationId", job, "version", 9, "status", "ISSUED")));
        call("POST", "/internal/results", CALLBACK, invalid).expect(204);
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
        results.finish(check(job), found(issued(job, "A-1")));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();

        call("POST", "/internal/results", CALLBACK, invalid).expect(204);
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
        assertThat(db.queryForObject("select blocked from jobs where id=?", Boolean.class, UUID.fromString(job))).isFalse();
        assertThat(db.queryForList("select action from history where event_id=? order by seq", String.class,
                UUID.fromString(event))).containsExactly("OPENED", "DUPLICATE");
        callback(event, issued(job, "A-1"));
        assertThat(get("/ops/problems", operator).get("total").intValue()).isOne();
    }

    private UUID deferredIncident() {
        call("POST", "/internal/results", CALLBACK, new byte[]{'{'}).expect(204);
        UUID id = db.queryForObject("select id from problems", UUID.class);
        problems.defer(id, "operator01", 1, "Первая проверка", Instant.now().plusSeconds(60));
        return id;
    }

    private void beforeSweep(UUID id, Runnable action) {
        // Expire under a row lock in this transaction. The scheduler cannot see
        // the changed deadline until after the competing action commits.
        transaction.executeWithoutResult(tx -> {
            db.update("update problems set defer_until=clock_timestamp()-interval '1 second' where id=?", id);
            Problem active = registry.problem(id, false);
            assertThat(active.state()).isEqualTo("ACTIVE");
            assertThat(active.version()).isEqualTo(2);
            action.run();
        });
        problems.expire();
    }

    private void assertReturnBefore(UUID id, String action) {
        assertThat(db.queryForList("select action from history where problem_id=? order by seq", String.class, id))
                .containsExactly("OPENED", "DEFERRED", "RETURNED", action);
        assertThat(registry.problem(id, false).version()).isEqualTo(4);
    }

    @Test
    void redeferBeforeSweepPreservesReturnAndRejectsStaleOperator() {
        UUID id = deferredIncident();
        beforeSweep(id, () -> problems.defer(id, "operator02", 2, "Вторая проверка", Instant.now().plusSeconds(60)));
        assertReturnBefore(id, "DEFERRED");
        assertThat(registry.problem(id, false).state()).isEqualTo("DEFERRED");
        post("/ops/problems/" + id + "/close", operator, Map.of("version",2,"comment","Поздно")).expect(409);
    }

    @Test
    void closeBeforeSweepPreservesReturn() {
        UUID id = deferredIncident();
        beforeSweep(id, () -> problems.close(id, "operator02", 2, "Проверено"));
        assertReturnBefore(id, "CLOSED");
        assertThat(registry.problem(id, false).state()).isEqualTo("RESOLVED");
    }

    @Test
    void recognitionBeforeSweepPreservesReturn() {
        String job = create();
        results.finish(queue.claim(), EmulatorClient.Result.failure(true,"HTTP 403", null));
        UUID id = db.queryForObject("select id from problems", UUID.class);
        problems.defer(id, "operator01", 1, "Первая проверка", Instant.now().plusSeconds(60));
        byte[] message = Input.JSON.writeValueAsBytes(Map.of("eventId", random(), "snapshot", accepted(job)));
        beforeSweep(id, () -> results.callback(UUID.randomUUID(), message));
        assertReturnBefore(id, "RESOLVED");
        assertThat(registry.problem(id, false).state()).isEqualTo("RESOLVED");
    }

    @Test
    void unauthorizedDeliveryStaysParkedUntilExplicitRecovery() {
        String job = create();
        for (int n = 1; n <= 2; n++) {
            replies.add(new Reply(401, Map.of(), null));
            WorkQueue.Attempt put = queue.claim();
            results.finish(put, client.execute(put));
            JsonNode state = get("/ops/jobs/" + job, operator);
            assertThat(state.get("job").get("status").stringValue()).isEqualTo("QUEUED");
            assertThat(state.get("nextAttemptAt").isNull()).isTrue();
            assertThat(state.get("problems").size()).isOne();
            assertThat(state.get("problems").get(0).get("reason").stringValue()).contains("401");
            assertThat(db.queryForObject("select suspended and due_at is null from work", Boolean.class)).isTrue();
            assertThat(queue.claim()).isNull();
            assertThat(requests).hasSize(n);
            post("/ops/jobs/" + job + "/retry", operator, Map.of()).expect(202);
        }
        WorkQueue.Attempt recovered = queue.claim();
        results.finish(recovered, client.execute(recovered));
        assertThat(get("/report", owner).get("total").intValue()).isOne();
        assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
        assertThat(requests).hasSize(3).doesNotHaveDuplicates().allMatch(s -> s.startsWith("PUT " + job + " "));
    }

    @Test
    void malformedSuccessfulGetPreservesKnowledgeUntilManualFoundRejection() {
        String job = create();
        callback(random(), accepted(job));
        String path = "/ops/jobs/" + job;
        JsonNode accepted = get(path, operator);
        replies.add(new Reply(200, new byte[]{'{'}, null));
        WorkQueue.Attempt invalid = check(job);
        results.finish(invalid, client.execute(invalid));
        JsonNode unknown = get(path, operator);
        assertThat(unknown.get("checkOutcome").stringValue()).isEqualTo("UNKNOWN");
        assertThat(unknown.get("external")).isEqualTo(accepted.get("external"));
        assertThat(unknown.get("externalObservedAt")).isEqualTo(accepted.get("externalObservedAt"));
        assertThat(unknown.get("problems").get(0).get("kind").stringValue()).isEqualTo("PROTOCOL");
        assertThat(unknown.get("problems").get(0).get("state").stringValue()).isEqualTo("ACTIVE");
        assertThat(queue.claim()).isNull();

        Snapshot rejected = new Snapshot(UUID.fromString(job), "Школа", "Участие", 2, Status.REJECTED,
                null, "Получатель не найден");
        replies.add(new Reply(200, rejected, null));
        WorkQueue.Attempt retry = check(job);
        results.finish(retry, client.execute(retry));
        JsonNode found = get(path, operator);
        assertThat(found.get("checkOutcome").stringValue()).isEqualTo("FOUND");
        assertThat(found.get("job").get("status").stringValue()).isEqualTo("REJECTED");
        assertThat(found.get("job").get("rejection").stringValue()).isEqualTo(rejected.rejection());
        assertThat(found.get("problems").get(0).get("state").stringValue()).isEqualTo("RESOLVED");
        assertThat(get("/report", owner).get("total").intValue()).isZero();
        assertThat(requests).containsExactly("GET " + job + " " + invalid.id(), "GET " + job + " " + retry.id());
    }

    @Test
    void realHttpRetryAfterAndProtocolClassification() {
        String job = create();
        for (int status : List.of(429, 503)) {
            replies.add(new Reply(status, Map.of(), "95"));
            WorkQueue.Attempt attempt = queue.claim();
            results.finish(attempt, client.execute(attempt));
            JsonNode state = get("/ops/jobs/" + job, operator);
            assertThat(Input.time(state.get("nextAttemptAt").stringValue())).isAfter(Instant.now().plusSeconds(90));
            db.update("update work set due_at=now()");
        }
        replies.add(new Reply(409, Map.of(), null));
        WorkQueue.Attempt attempt = queue.claim();
        results.finish(attempt, client.execute(attempt));
        assertThat(queue.claim()).isNull();
        assertThat(get("/ops/jobs/" + job, operator).get("job").get("status").stringValue()).isEqualTo("QUEUED");
        replies.add(new Reply(404, Map.of("code","NOT_FOUND","operationId",random()), null));
        WorkQueue.Attempt check = check(job);
        results.finish(check, client.execute(check));
        assertThat(get("/ops/jobs/" + job, operator).get("checkOutcome").stringValue()).isEqualTo("UNKNOWN");
        replies.add(new Reply(404, Map.of("code","NOT_FOUND","operationId",job), null));
        check = check(job);
        results.finish(check, client.execute(check));
        assertThat(get("/ops/jobs/" + job, operator).get("checkOutcome").stringValue()).isEqualTo("NOT_FOUND");
        assertThat(queue.claim()).isNull();
        assertThat(requests).hasSize(5);
    }

    @Test
    void dispatcherExecutesHttpAndRestoresDelayedOperationByGet() throws Exception {
        String job = create();
        Delivery delivery = new Delivery(queue, client, results, problems, db, settings);
        try {
            replies.add(new Reply(202, accepted(job), null));
            delivery.dispatch();
            org.awaitility.Awaitility.await().until(() ->
                    registry.exchange(UUID.fromString(job)).job().status() == Status.ACCEPTED);
            db.update("update jobs set accepted_at=clock_timestamp()-interval '1 minute'");
            db.update("update work set due_at=now()");
            delivery.detectDelays();
            assertThat(get("/ops/problems", operator).get("items").get(0).get("kind").stringValue()).isEqualTo("DELAY");
            delivery.dispatch();
            org.awaitility.Awaitility.await().until(() ->
                    registry.exchange(UUID.fromString(job)).job().status() == Status.ISSUED);
            assertThat(get("/ops/problems", operator).get("total").intValue()).isZero();
            assertThat(requests).hasSize(2);
            assertThat(requests.remove()).startsWith("PUT " + job);
            assertThat(requests.remove()).startsWith("GET " + job);
        } finally {
            delivery.stop();
        }
    }
}
