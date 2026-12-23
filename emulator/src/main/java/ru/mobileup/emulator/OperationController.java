package ru.mobileup.emulator;

import java.time.Duration;
import java.util.Set;
import java.util.UUID;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.JsonNode;

@RestController
class OperationController {
    private final OperationService operations;
    private final ServiceCredentials credentials;
    private final JdbcTemplate db;

    OperationController(OperationService operations, ServiceCredentials credentials, JdbcTemplate db) {
        this.operations = operations;
        this.credentials = credentials;
        this.db = db;
    }

    @GetMapping("/health")
    public ResponseEntity<Void> health() {
        db.queryForObject("SELECT 1", Integer.class);
        return ResponseEntity.ok().build();
    }

    @PutMapping("/operations/{id}")
    public ResponseEntity<?> put(@PathVariable String id,
            @RequestHeader(value = HttpHeaders.AUTHORIZATION, required = false) String auth,
            @RequestHeader(value = "X-Attempt-Id", required = false) String attemptId,
            HttpServletRequest request) {
        credentials.authorizeDelivery(auth);
        UUID operationId = RequestValidation.uuid(id);
        UUID attempt = RequestValidation.uuid(attemptId);
        JsonNode body = RequestValidation.body(request, Set.of("recipient", "type"));
        String recipient = RequestValidation.text(body, "recipient", 120);
        String type = RequestValidation.text(body, "type", 64);
        OperationService.PutResult result = operations.put(operationId, attempt, recipient, type);
        if (result.snapshot() == null) {
            return failure(result.status());
        }
        if (result.loseResponse()) {
            return ResponseEntity.ok(waitForMissedResponse(operationId));
        }
        return ResponseEntity.status(result.status()).body(result.snapshot());
    }

    @GetMapping("/operations/{id}")
    public ResponseEntity<?> get(@PathVariable String id,
            @RequestHeader(value = HttpHeaders.AUTHORIZATION, required = false) String auth,
            @RequestHeader(value = "X-Attempt-Id", required = false) String attemptId) {
        credentials.authorizeDelivery(auth);
        UUID operationId = RequestValidation.uuid(id);
        UUID attempt = RequestValidation.uuid(attemptId);
        OperationService.GetResult result = operations.get(operationId, attempt);
        return switch (result.status()) {
            case 200 -> ResponseEntity.ok(result.snapshot());
            case 404 -> ResponseEntity.status(404).body(new NotFound("NOT_FOUND", operationId));
            default -> failure(result.status());
        };
    }

    private Snapshot waitForMissedResponse(UUID id) {
        // The PUT transaction already committed. Holding this request or losing its
        // connection cannot hold a DB lock or undo issuance.
        long deadline = System.nanoTime() + Duration.ofSeconds(30).toNanos();
        try {
            while (System.nanoTime() < deadline) {
                Snapshot snapshot = operations.snapshot(id);
                if (snapshot.version() == 2) {
                    Thread.sleep(4000);
                    return snapshot;
                }
                Thread.sleep(50);
            }
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
        }
        throw new ApiException(503, "UNAVAILABLE", "Ответ внешней системы временно недоступен");
    }

    private ResponseEntity<ApiError> failure(int status) {
        ApiError error = switch (status) {
            case 400 -> new ApiError("BAD_REQUEST", "Внешняя система отклонила формат запроса");
            case 403 -> new ApiError("FORBIDDEN", "Доступ к внешней системе запрещён");
            case 409 -> new ApiError("CONFLICT", "Конфликт содержания внешней операции");
            case 429 -> new ApiError("RATE_LIMIT", "Лимит частоты обращений к внешней системе");
            default -> new ApiError("UNAVAILABLE", "Внешняя система временно недоступна");
        };
        ResponseEntity.BodyBuilder builder = ResponseEntity.status(status);
        if (status == 429) {
            builder.header(HttpHeaders.RETRY_AFTER, "3");
        }
        return builder.body(error);
    }

    private record NotFound(String code, UUID operationId) {}
}
