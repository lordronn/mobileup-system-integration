package ru.mobileup.cert;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;
import java.util.concurrent.ThreadLocalRandom;

import static ru.mobileup.cert.Model.*;

@Service
class WorkQueue {
    record Attempt(UUID id, UUID job, String recipient, String type, String action,
                   long discrepancy, int failures, boolean suspended) {
        boolean check() { return action.equals("GET"); }
    }

    private final JdbcTemplate db;
    private final Registry registry;
    private final Problems problems;
    private final ExchangeSettings settings;

    WorkQueue(JdbcTemplate db, Registry registry, Problems problems, ExchangeSettings settings) {
        this.db = db;
        this.registry = registry;
        this.problems = problems;
        this.settings = settings;
    }

    @Transactional
    void manual(UUID job, String action, String actor) {
        Locked state = registry.lock(job).orElseThrow(ApiError::missing);
        if (action.equals("PUT") && !state.canRetry()) throw ApiError.conflict();
        int changed = db.update("""
                insert into work(job_id,action,due_at,manual) values(?,?,clock_timestamp(),true)
                on conflict(job_id,action) do update set manual=true,due_at=greatest(work.earliest,clock_timestamp())
                where work.lease_id is null
                """, job, action);
        if (changed == 0) throw ApiError.conflict();
        registry.audit(job, null, actor, "REQUESTED", action.equals("GET")
                ? "Запрошена сверка." : "Запрошен повтор доставки.", null, null, null);
    }

    void ensureCheck(UUID job) {
        db.update("""
                insert into work(job_id,action,due_at) values(?,'GET',clock_timestamp()+?*interval '1 millisecond')
                on conflict(job_id,action) do nothing
                """, job, settings.checkDelayMs());
    }

    @Transactional
    Attempt claim() {
        Attempt attempt = db.query("""
                select j.id,j.recipient,j.type,j.discrepancy,w.action,w.failures,w.suspended
                from work w join jobs j on j.id=w.job_id
                where w.due_at<=statement_timestamp()
                and (w.action='GET' or (j.status='QUEUED' and not j.blocked))
                order by w.due_at limit 1 for no key update of j skip locked
                """, (rs, i) -> new Attempt(UUID.randomUUID(), rs.getObject("id", UUID.class),
                rs.getString("recipient"), rs.getString("type"), rs.getString("action"),
                rs.getLong("discrepancy"), rs.getInt("failures"), rs.getBoolean("suspended")))
                .stream().findFirst().orElse(null);
        if (attempt == null) return null;
        // Recheck under the operation lock. A concurrent transaction might have
        // changed work between the statement snapshot and acquisition of the lock.
        if (db.update("""
                update work set lease_id=?,due_at=clock_timestamp()+?*interval '1 second'
                where job_id=? and action=? and due_at<=clock_timestamp()
                """, attempt.id(), settings.leaseSeconds(), attempt.job(), attempt.action()) == 0) return null;
        registry.audit(attempt.job(), null, "Сервис", attempt.action() + "_STARTED",
                "Начата попытка " + attempt.action() + ". До получения ответа исход неизвестен.",
                attempt.id(), null, null);
        return attempt;
    }

    boolean owns(Attempt attempt) {
        return db.queryForObject("select exists(select 1 from work where job_id=? and action=? and lease_id=?)",
                Boolean.class, attempt.job(), attempt.action(), attempt.id());
    }

    void done(UUID job, String action) {
        db.update("delete from work where job_id=? and action=?", job, action);
    }

    void fail(Attempt a, boolean permanent, String reason, Instant retryAfter) {
        int failures = a.failures() + 1;
        boolean suspend = permanent || a.suspended();
        if (permanent || failures >= settings.attentionAfter()) {
            String kind = permanent ? "PROTOCOL" : a.check() ? "RECONCILIATION" : "DELIVERY";
            problems.open(a.job(), a.action(), kind, reason, a.id(), null);
        }
        Timestamp earliest = retryAfter == null ? null : Timestamp.from(retryAfter);
        long base = settings.retryBaseSeconds() * (1L << Math.min(failures - 1, 20));
        int cap = a.check() ? Math.min(settings.retryCapSeconds(), settings.reconcileSeconds()) : settings.retryCapSeconds();
        double delay = Math.min(cap, Math.min(base, cap) * ThreadLocalRandom.current().nextDouble(0.9, 1.1));
        db.update("""
                update work set lease_id=null, failures=?, suspended=?, earliest=?,
                    due_at=case when ? then null else greatest(clock_timestamp()+?*interval '1 second',?) end
                where job_id=? and action=?
                """, failures, suspend, earliest, suspend, delay, earliest, a.job(), a.action());
        registry.audit(a.job(), null, "Сервис", a.action() + "_FAILED",
                reason + (suspend ? " Автоповтор остановлен." : " Повтор запланирован."), a.id(), null, null);
    }
}
