package ru.mobileup.cert;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.JsonNode;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.Timestamp;
import java.util.HexFormat;
import java.util.UUID;

import static ru.mobileup.cert.Model.*;
import static ru.mobileup.cert.WorkQueue.Attempt;

@Service
class Results {
    private final JdbcTemplate db;
    private final Registry registry;
    private final Problems problems;
    private final WorkQueue queue;

    Results(JdbcTemplate db, Registry registry, Problems problems, WorkQueue queue) {
        this.db = db;
        this.registry = registry;
        this.problems = problems;
        this.queue = queue;
    }

    @Transactional
    void callback(UUID attempt, byte[] body) {
        JsonNode root;
        try {
            root = Input.parse(body);
        } catch (ApiError ex) {
            incident("Неразбираемое уведомление.", attempt, null);
            return;
        }
        UUID event = Protocol.identify(root, "eventId");
        UUID operation = Protocol.identify(root.get("snapshot"), "operationId");
        Snapshot snapshot = null;
        try {
            Input.fields(root, "eventId", "snapshot");
            snapshot = Protocol.snapshot(root.get("snapshot"));
        } catch (ApiError ignored) {
            // Invalid snapshots still reserve their event ID. Never log their raw contents.
        }
        String canonical = snapshot == null ? fingerprint(body) : Input.JSON.writeValueAsString(snapshot);
        boolean duplicate = event != null && db.update("""
                insert into events(event_id,canonical) values(?,?) on conflict do nothing
                """, event, canonical) == 0;
        boolean changed = duplicate && !canonical.equals(db.queryForObject(
                "select canonical from events where event_id=?", String.class, event));

        Locked state = operation == null ? null : registry.lock(operation).orElse(null);
        if (state == null && duplicate && !changed) {
            UUID original = db.queryForObject("""
                    select problem_id from history where event_id=? and job_id is null order by seq limit 1
                    """, UUID.class, event);
            registry.audit(null, original, "Эмулятор", "DUPLICATE", "Повтор несопоставленного уведомления.",
                    attempt, event, null);
        } else if (state == null) {
            incident(changed ? "Событие повторно использовано с другими данными." :
                    "Не удалось установить задание для уведомления.", attempt, event);
        } else if (changed) {
            conflict(operation, "Изменено содержимое события.", attempt, event);
        } else if (duplicate) {
            registry.audit(operation, null, "Эмулятор", "DUPLICATE", "Повтор уже сохранённого события.",
                    attempt, event, null);
        } else if (snapshot == null || event == null) {
            conflict(operation, "Некорректное уведомление или версия снимка.", attempt, event);
        } else {
            accept(state, snapshot, attempt, event, false);
        }
    }

    private static String fingerprint(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private void incident(String reason, UUID attempt, UUID event) {
        problems.open(null, "CALLBACK", "INBOUND", reason, attempt, event);
    }

    @Transactional
    void finish(Attempt a, EmulatorClient.Result result) {
        UUID id = a.job();
        Locked state = registry.lock(id).orElseThrow();
        if (!queue.owns(a)) {
            registry.audit(id, null, "Сервис", "STALE_ATTEMPT", "Ответ устаревшей попытки " + a.action()
                    + " не применён.", a.id(), null, null);
            return;
        }
        if (result.reason() != null) {
            if (a.check()) checked(id, "UNKNOWN");
            queue.fail(a, result.permanent(), result.reason(), result.retryAfter());
            return;
        }

        queue.done(id, a.action());
        if (a.check()) {
            checked(id, result.absent() ? "NOT_FOUND" : "FOUND");
            problems.resolve(id, "GET", "Связь для сверки восстановлена.", a.id(), null);
        }
        if (result.absent()) {
            if (state.job().status() != Status.QUEUED) {
                conflict(id, "NOT_FOUND противоречит ранее полученным данным.", a.id(), null);
            } else {
                // Before any confirmed acceptance, absence authorizes the same PUT.
                // Keep the discrepancy open until a subsequent compatible FOUND.
                if (state.blocked() && state.discrepancy() == a.discrepancy()) {
                    db.update("update jobs set blocked=false where id=?", id);
                    db.update("""
                            insert into work(job_id,action,due_at) values(?,'PUT',clock_timestamp())
                            on conflict(job_id,action) do update set due_at=greatest(work.earliest,clock_timestamp())
                            where not work.suspended
                            """, id);
                }
                if (state.discrepancy() != 0) queue.ensureCheck(id);
                registry.audit(id, null, "Сервис", "NOT_FOUND", "Операция отсутствует. Допустима доставка с прежним ID.",
                        a.id(), null, null);
            }
            return;
        }
        boolean freshCheck = a.check() && state.discrepancy() == a.discrepancy();
        accept(state, result.snapshot(), a.id(), null, freshCheck);
    }

    private void checked(UUID id, String outcome) {
        db.update("update jobs set checked_at=clock_timestamp(),check_outcome=? where id=?", outcome, id);
    }

    private void conflict(UUID job, String reason, UUID attempt, UUID event) {
        db.update("update jobs set blocked=true,discrepancy=discrepancy+1 where id=?", job);
        db.update("update work set due_at=null,lease_id=null where job_id=? and action='PUT'", job);
        problems.open(job, "SNAPSHOT", "CONFLICT", reason, attempt, event);
        queue.ensureCheck(job);
    }

    private void accept(Locked current, Snapshot snapshot, UUID attempt, UUID event, boolean freshCheck) {
        Job job = current.job();
        UUID id = job.id();
        Status next = snapshot.status();
        String actor = event == null ? "Сервис" : "Эмулятор";
        if (!id.equals(snapshot.operationId()) || !job.recipient().equals(snapshot.recipient())
                || !job.type().equals(snapshot.type())
                || (job.complete() && snapshot.version() == 2 && !job.snapshot().equals(snapshot))) {
            conflict(id, "Снимок " + next + " противоречит содержанию или подтверждённому итогу.", attempt, event);
            return;
        }
        if (job.complete() && next == Status.ACCEPTED) {
            registry.audit(id, null, actor, "STALE", "Получено устаревшее подтверждение приёма.", attempt, event, null);
            if (current.discrepancy() != 0) queue.ensureCheck(id);
            return;
        }

        if (job.status() != next) {
            Certificate cert = snapshot.certificate();
            db.update("""
                    update jobs set status=?,updated_at=clock_timestamp(),observed_at=clock_timestamp(),
                    accepted_at=coalesce(accepted_at,clock_timestamp()),
                    completed_at=case when ? then clock_timestamp() end,
                    certificate_number=?,issued_at=?,issued_iso=?,rejection=? where id=?
                    """, next.name(), snapshot.version() == 2, cert == null ? null : cert.number(),
                    cert == null ? null : Timestamp.from(cert.issuedAt()), cert == null ? null : cert.issuedAt().toString(),
                    snapshot.rejection(), id);
            String message = switch (next) {
                case ACCEPTED -> "Внешняя система приняла задание. Ожидаем результат.";
                case ISSUED -> "Сертификат выдан.";
                case REJECTED -> "Внешняя система отказала в выдаче.";
                default -> throw new IllegalStateException();
            };
            registry.audit(id, null, actor, next.name(), job.status() + " → " + next + ". " + message,
                    attempt, event, message);
        } else {
            db.update("update jobs set observed_at=clock_timestamp() where id=?", id);
            registry.audit(id, null, actor, "CONFIRMED", "Повторно подтверждено состояние " + next + ".",
                    attempt, event, null);
        }

        queue.done(id, "PUT");
        problems.resolve(id, "PUT", "Приём операции подтверждён.", attempt, event);
        if (freshCheck && current.discrepancy() != 0) {
            db.update("update jobs set blocked=false,discrepancy=0 where id=?", id);
            problems.resolve(id, "SNAPSHOT", "Новая сверка подтвердила совместимый снимок.", attempt, event);
        }
        boolean unresolved = current.discrepancy() != 0 && !freshCheck;
        if (snapshot.version() == 2) {
            problems.resolve(id, "WAIT", "Получен итог операции.", attempt, event);
            // Do not cancel an in-flight check, a pending operator action or
            // a suspended check that still requires explicit recovery.
            if (!unresolved) db.update("""
                    delete from work where job_id=? and action='GET' and lease_id is null
                    and not suspended and not manual and failures=0
                    """, id);
        }
        if (next == Status.ACCEPTED || unresolved) queue.ensureCheck(id);
    }
}
