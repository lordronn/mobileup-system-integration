package ru.mobileup.cert;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;

import static ru.mobileup.cert.Model.*;

@Service
class Problems {
    private final JdbcTemplate db;
    private final Registry registry;

    Problems(JdbcTemplate db, Registry registry) {
        this.db = db;
        this.registry = registry;
    }

    void open(UUID job, String boundary, String kind, String reason, UUID attempt, UUID event) {
        UUID proposed = UUID.randomUUID();
        UUID id = db.queryForObject("""
                insert into problems(id,job_id,boundary,kind,reason) values(?,?,?,?,?)
                on conflict (job_id,boundary,kind) where not resolved
                do update set updated_at=clock_timestamp()
                returning id
                """, UUID.class, proposed, job, boundary, kind, reason);
        registry.audit(job, id, "Сервис", proposed.equals(id) ? "OPENED" : "REPEATED",
                boundary + " · " + reason, attempt, event, null);
    }

    void resolve(UUID job, String boundary, String message, UUID attempt, UUID event) {
        db.queryForList("""
                select id from problems where job_id=? and boundary=? and not resolved order by id for update
                """, UUID.class, job, boundary).forEach(id -> {
            markResolved(id);
            registry.audit(job, id, "Сервис", "RESOLVED", message, attempt, event, null);
        });
    }

    private void markResolved(UUID id) {
        returnIfDue(id);
        db.update("update problems set resolved=true,updated_at=clock_timestamp(),version=version+1 where id=?", id);
    }

    @Transactional
    Problem defer(UUID id, String actor, long version, String reason, Instant until) {
        Problem p = registry.problem(id, true);
        if (!p.state().equals("ACTIVE") || version != p.version()) throw ApiError.conflict();
        returnIfDue(id);
        if (db.update("""
                update problems set defer_reason=?, defer_until=?, version=version+1, updated_at=clock_timestamp()
                where id=? and ?>clock_timestamp()
                """, reason, Timestamp.from(until), id, Timestamp.from(until)) != 1) throw ApiError.invalid();
        registry.audit(p.jobId(), id, actor, "DEFERRED", "Разбор отложен до " + until + ". " + reason, null, null, null);
        return registry.problem(id, false);
    }

    @Transactional
    Problem close(UUID id, String actor, long version, String comment) {
        Problem p = registry.problem(id, true);
        if (!p.canClose() || version != p.version()) throw ApiError.conflict();
        markResolved(id);
        registry.audit(null, id, actor, "CLOSED", "Разбор завершён. " + comment, null, null, null);
        return registry.problem(id, false);
    }

    // Visibility is determined directly by problem_states, independently of this audit pass.
    @Scheduled(fixedDelay = 1000)
    @Transactional
    void expire() {
        db.queryForList("""
                select id from problems where not resolved and defer_until<=statement_timestamp()
                for update skip locked
                """, UUID.class).forEach(this::returnIfDue);
    }

    // All callers hold the row lock. Validate the version the operator saw before
    // consuming a pending return, then advance once per transition in this transaction.
    private void returnIfDue(UUID id) {
        db.query("""
                update problems set defer_reason=null,defer_until=null,updated_at=clock_timestamp(),version=version+1
                where id=? and not resolved and defer_until<=clock_timestamp() returning job_id
                """, rs -> {
            registry.audit(rs.getObject(1, UUID.class), id, "Сервис", "RETURNED",
                    "Срок отложения истёк. Проблема вернулась в очередь.", null, null, null);
        }, id);
    }
}
