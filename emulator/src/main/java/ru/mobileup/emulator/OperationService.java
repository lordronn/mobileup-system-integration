package ru.mobileup.emulator;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

@Service
class OperationService {
    private static final Set<String> SUPPORTED_TYPES = Set.of("Участие", "Обучение", "Достижение");
    private static final String SNAPSHOT_QUERY = """
            SELECT o.id, o.recipient, o.type, o.status, o.rejection, c.number, c.issued_at
              FROM operations o LEFT JOIN certificates c ON c.operation_id = o.id
             WHERE o.id = ?
            """;
    private final JdbcTemplate db;
    private final ObjectMapper json;

    OperationService(JdbcTemplate db, ObjectMapper json) {
        this.db = db;
        this.json = json;
    }

    // The request journal, initial operation and pending execution are committed together.
    // Scenario-induced failures are returned as values so the attempt journal still commits.
    @Transactional
    public PutResult put(UUID id, UUID attempt, String recipient, String type) {
        log(id, attempt, "PUT");
        Snapshot prior = snapshot(id);
        if (prior != null && !sameContent(prior, recipient, type)) {
            return new PutResult(409, null, false);
        }
        ScenarioMode mode = mode(recipient);
        int simulatedFailure = failureStatus(mode);
        if (simulatedFailure != 0) {
            return new PutResult(simulatedFailure, null, false);
        }
        boolean inserted = db.update("""
                INSERT INTO operations(id, recipient, type) VALUES (?, ?, ?)
                ON CONFLICT (id) DO NOTHING
                """, id, recipient, type) == 1;
        Snapshot current = snapshot(id);
        if (!sameContent(current, recipient, type)) {
            return new PutResult(409, null, false);
        }
        return new PutResult(current.version() == 1 ? 202 : 200, current,
                inserted && mode == ScenarioMode.LOSE_RESPONSE);
    }

    @Transactional
    public GetResult get(UUID id, UUID attempt) {
        log(id, attempt, "GET");
        Snapshot current = snapshot(id);
        if (current == null) {
            return new GetResult(404, null);
        }
        return switch (mode(current.recipient())) {
            case UNAVAILABLE -> new GetResult(503, null);
            case MISSING -> new GetResult(404, null);
            default -> new GetResult(200, current);
        };
    }

    @Transactional
    public void setScenario(String recipient, ScenarioMode mode) {
        db.update("""
                INSERT INTO scenarios(recipient, mode) VALUES (?, ?)
                ON CONFLICT (recipient) DO UPDATE SET mode = EXCLUDED.mode
                """, recipient, mode.name());
    }

    Snapshot snapshot(UUID id) {
        List<Snapshot> rows = db.query(SNAPSHOT_QUERY, OperationService::mapSnapshot, id);
        return rows.isEmpty() ? null : rows.get(0);
    }

    @Transactional
    public void executeReady() {
        List<PendingOperation> ready = db.query("""
                SELECT o.id, o.recipient, o.type, coalesce(s.mode, 'NORMAL') AS mode
                  FROM operations o LEFT JOIN scenarios s ON s.recipient = o.recipient
                 WHERE o.status = 'ACCEPTED' AND o.execute_after <= now()
                   AND coalesce(s.mode, 'NORMAL') <> 'DELAY_EXECUTION'
                 ORDER BY o.execute_after, o.id
                 LIMIT 64 FOR UPDATE OF o SKIP LOCKED
                """, (rs, i) -> new PendingOperation(rs.getObject("id", UUID.class),
                rs.getString("recipient"), rs.getString("type"),
                ScenarioMode.valueOf(rs.getString("mode"))));
        for (PendingOperation operation : ready) {
            execute(operation);
        }
    }

    private void execute(PendingOperation operation) {
        UUID id = operation.id();
        if (SUPPORTED_TYPES.contains(operation.type())) {
            db.update("INSERT INTO certificates(operation_id) VALUES (?)", id);
            db.update("UPDATE operations SET status = 'ISSUED' WHERE id = ?", id);
        } else {
            db.update("UPDATE operations SET status = 'REJECTED', rejection = ? WHERE id = ?",
                    "Тип сертификата не поддерживается внешней системой", id);
        }

        // Build the exact final snapshot from committed business data; keep a durable
        // obligation for every outgoing event in this same transaction.
        Snapshot result = snapshot(id);
        UUID eventId = UUID.randomUUID();
        String payload = json.writeValueAsString(new Event(eventId, result));
        switch (operation.mode()) {
            case MALFORMED -> {
                queue(id, 1, UUID.randomUUID(), "{");
                queue(id, 2, eventId, payload);
            }
            case DUPLICATE -> {
                queue(id, 1, eventId, payload);
                queue(id, 2, eventId, payload);
            }
            case REVERSE -> {
                queue(id, 1, eventId, payload);
                UUID olderEventId = UUID.randomUUID();
                Snapshot accepted = Snapshot.accepted(id, operation.recipient(), operation.type());
                queue(id, 2, olderEventId, json.writeValueAsString(new Event(olderEventId, accepted)));
            }
            default -> queue(id, 1, eventId, payload);
        }
    }

    private void queue(UUID id, int step, UUID eventId, String body) {
        db.update("""
                INSERT INTO notifications(operation_id, step, event_id, payload) VALUES (?, ?, ?, ?)
                """, id, step, eventId, body);
    }

    private void log(UUID id, UUID attempt, String method) {
        db.update("INSERT INTO requests(operation_id, attempt_id, method) VALUES (?, ?, ?)",
                id, attempt, method);
    }

    private ScenarioMode mode(String recipient) {
        List<String> modes = db.queryForList("SELECT mode FROM scenarios WHERE recipient = ?",
                String.class, recipient);
        return modes.isEmpty() ? ScenarioMode.NORMAL : ScenarioMode.valueOf(modes.get(0));
    }

    private static int failureStatus(ScenarioMode mode) {
        return switch (mode) {
            case UNAVAILABLE -> 503;
            case AUTH_ERROR -> 403;
            case BAD_REQUEST -> 400;
            case CONFLICT -> 409;
            case RATE_LIMIT -> 429;
            default -> 0;
        };
    }

    private static boolean sameContent(Snapshot snapshot, String recipient, String type) {
        return snapshot.recipient().equals(recipient) && snapshot.type().equals(type);
    }

    private static Snapshot mapSnapshot(ResultSet rs, int row) throws SQLException {
        UUID id = rs.getObject("id", UUID.class);
        String recipient = rs.getString("recipient");
        String type = rs.getString("type");
        String status = rs.getString("status");
        if ("ACCEPTED".equals(status)) {
            return Snapshot.accepted(id, recipient, type);
        }
        Snapshot.Certificate certificate = "ISSUED".equals(status)
                ? new Snapshot.Certificate(rs.getString("number"),
                        rs.getObject("issued_at", OffsetDateTime.class).toInstant().toString())
                : null;
        return new Snapshot(id, recipient, type, 2, status, certificate, rs.getString("rejection"));
    }

    record PutResult(int status, Snapshot snapshot, boolean loseResponse) {}
    record GetResult(int status, Snapshot snapshot) {}
    private record PendingOperation(UUID id, String recipient, String type, ScenarioMode mode) {}
    private record Event(UUID eventId, Snapshot snapshot) {}
}
