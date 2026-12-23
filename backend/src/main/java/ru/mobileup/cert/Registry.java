package ru.mobileup.cert;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;

import static ru.mobileup.cert.Model.*;

@Repository
class Registry {
    private static final String JOB = """
            j.*, exists(select 1 from problems p where p.job_id=j.id and not p.resolved) attention
            """;
    // Both sides are canonical UTC Instant strings. Removing the final Z makes
    // a shorter fraction sort before any later instant with the same prefix.
    // PostgreSQL timestamptz alone would round both instants to microseconds.
    private static final String ISSUED_TIME = "rtrim(j.issued_iso,'Z') collate \"C\"";
    private final JdbcTemplate db;

    Registry(JdbcTemplate db) { this.db = db; }

    static Instant time(ResultSet rs, String column) throws SQLException {
        Timestamp value = rs.getTimestamp(column);
        return value == null ? null : value.toInstant();
    }

    static Job job(ResultSet rs, int row) throws SQLException {
        String number = rs.getString("certificate_number");
        return new Job(rs.getObject("id", UUID.class), rs.getString("recipient"), rs.getString("type"),
                Status.valueOf(rs.getString("status")), time(rs, "created_at"), time(rs, "updated_at"),
                rs.getObject("parent_id", UUID.class),
                number == null ? null : new Certificate(number, Instant.parse(rs.getString("issued_iso"))),
                rs.getString("rejection"), rs.getBoolean("attention"));
    }

    private static Locked state(ResultSet rs) throws SQLException {
        return new Locked(job(rs, 0), rs.getLong("discrepancy"), rs.getBoolean("blocked"), time(rs, "accepted_at"));
    }

    Optional<Locked> lock(UUID id) {
        return db.query("select " + JOB + " from jobs j where j.id=? for no key update of j",
                (rs, i) -> state(rs), id).stream().findFirst();
    }

    static Problem problem(ResultSet rs, int row) throws SQLException {
        UUID job = rs.getObject("job_id", UUID.class);
        return new Problem(rs.getObject("id", UUID.class), job, rs.getString("kind"), rs.getString("state"),
                rs.getString("reason"), time(rs, "created_at"), time(rs, "updated_at"), rs.getLong("version"),
                time(rs, "defer_until"), rs.getString("defer_reason"), job == null && !rs.getBoolean("resolved"));
    }

    Problem problem(UUID id, boolean lock) {
        return db.query("select * from problem_states where id=?" + (lock ? " for update" : ""), Registry::problem, id)
                .stream().findFirst().orElseThrow(ApiError::missing);
    }

    void audit(UUID job, UUID problem, String actor, String action, String message, UUID attempt, UUID event, String visible) {
        db.update("""
                insert into history(job_id,problem_id,actor,action,message,attempt_id,event_id,public_message)
                values(?,?,?,?,?,?,?,?)
                """, job, problem, actor, action, message, attempt, event, visible);
    }

    private List<History> history(UUID job, UUID problem, boolean personal) {
        String where = job == null ? "problem_id=?" : "job_id=?";
        if (personal) where += " and public_message is not null";
        return db.query("select * from history where " + where + " order by seq", (rs, row) ->
                new History(time(rs, "at"), personal ? "Сервис" : rs.getString("actor"),
                        rs.getString("action"), rs.getString(personal ? "public_message" : "message"),
                        personal ? null : rs.getObject("attempt_id", UUID.class),
                        personal ? null : rs.getObject("event_id", UUID.class)), job == null ? problem : job);
    }

    @Transactional
    Creation create(String owner, UUID request, String recipient, String type, UUID parent) {
        // Serialize competing intents before checking the parent. A changed parent
        // on a replay is a conflict even when it would itself be an invalid link.
        db.query("select pg_advisory_xact_lock(hashtextextended(?,0))", rs -> {}, owner + "/" + request);
        Optional<Job> existing = db.query("select " + JOB + " from jobs j where owner_id=? and request_id=?",
                Registry::job, owner, request).stream().findFirst();
        if (existing.isPresent()) {
            Job job = existing.get();
            if (!recipient.equals(job.recipient()) || !type.equals(job.type()) || !Objects.equals(parent, job.parentId()))
                throw new ApiError(409, "INTENT_CONFLICT", "С этим ключом уже сохранено другое поручение.");
            return new Creation(job, false);
        }
        if (parent != null) {
            Status parentStatus = db.query("select status from jobs where owner_id=? and id=?",
                    (rs, i) -> Status.valueOf(rs.getString(1)), owner, parent)
                    .stream().findFirst().orElseThrow(ApiError::missing);
            if (parentStatus != Status.REJECTED) throw ApiError.conflict();
        }
        UUID id = UUID.randomUUID();
        db.update("insert into jobs(id,owner_id,request_id,recipient,type,parent_id) values(?,?,?,?,?,?)",
                id, owner, request, recipient, type, parent);
        db.update("insert into work(job_id,action,due_at) values(?,'PUT',clock_timestamp())", id);
        audit(id, null, owner, "CREATED", "Поручение сохранено. Доставка запланирована.", null, null,
                "Задание принято приложением.");
        return new Creation(lock(id).orElseThrow().job(), true);
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    Map<String,Object> card(String owner, UUID id) {
        Job job = db.query("select " + JOB + " from jobs j where owner_id=? and id=?", Registry::job, owner, id)
                .stream().findFirst().orElseThrow(ApiError::missing);
        List<UUID> children = db.queryForList("select id from jobs where owner_id=? and parent_id=? order by created_at,id",
                UUID.class, owner, id);
        return Map.of("job", job, "childIds", children, "history", history(id, null, true));
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    Exchange exchange(UUID id) {
        List<Problem> problems = db.query("select * from problem_states where job_id=? order by created_at desc,id",
                Registry::problem, id);
        List<History> history = history(id, null, false);
        return db.query("select " + JOB + ",(select min(due_at) from work where job_id=j.id) next_at from jobs j where j.id=?",
                (rs, i) -> {
                    Locked state = state(rs);
                    Job job = state.job();
                    return new Exchange(job, job.snapshot(), time(rs, "observed_at"), time(rs, "checked_at"),
                            rs.getString("check_outcome"), time(rs, "next_at"), state.canRetry(), true, problems, history);
                }, id).stream().findFirst().orElseThrow(ApiError::missing);
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    ProblemDetail detail(UUID id) {
        Problem p = problem(id, false);
        return new ProblemDetail(p, p.jobId() == null ? null : exchange(p.jobId()), history(null, id, false));
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    Page<Job> jobs(String owner, String status, String q, boolean report, String from, String to, int page, int size) {
        String sql = " from jobs j where true";
        List<Object> args = new ArrayList<>();
        if (owner != null) { sql += " and j.owner_id=?"; args.add(owner); }
        if (status != null) {
            if (Arrays.stream(Status.values()).noneMatch(v -> v.name().equals(status))) throw ApiError.invalid();
            sql += " and j.status=?";
            args.add(status);
        }
        Instant start = from == null ? null : Input.time(from);
        Instant end = to == null ? null : Input.time(to);
        if (start != null && end != null && !start.isBefore(end)) throw ApiError.invalid();
        if (start != null) { sql += " and " + ISSUED_TIME + ">=rtrim(?,'Z')"; args.add(start.toString()); }
        if (end != null) { sql += " and " + ISSUED_TIME + "<rtrim(?,'Z')"; args.add(end.toString()); }
        sql += search(q, args);
        return page(JOB, sql, report ? ISSUED_TIME + " desc,j.id" : "j.created_at desc,j.id", args, page, size, Registry::job);
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    Page<Problem> problems(String state, String q, int page, int size) {
        if (!Set.of("ACTIVE", "DEFERRED", "RESOLVED").contains(state)) throw ApiError.invalid();
        List<Object> args = new ArrayList<>();
        args.add(state);
        String sql = " from problem_states p left join jobs j on j.id=p.job_id where p.state=?" + search(q, args);
        return page("p.*", sql, "p.created_at desc,p.id", args, page, size, Registry::problem);
    }

    private String search(String q, List<Object> args) {
        if (q == null || q.isBlank()) return "";
        args.add(Input.text(q, 256).toLowerCase(Locale.ROOT));
        args.add(q.strip());
        return " and (j.id::text=? or j.certificate_number=?)";
    }

    private <T> Page<T> page(String columns, String sql, String order, List<Object> args,
                             int page, int size, RowMapper<T> mapper) {
        if (page < 0 || size < 1 || size > 100) throw ApiError.invalid();
        long total = db.queryForObject("select count(*)" + sql, Long.class, args.toArray());
        args.add(size);
        args.add((long) page * size);
        List<T> rows = db.query("select " + columns + sql + " order by " + order + " limit ? offset ?", mapper, args.toArray());
        return new Page<>(rows, total, page, size);
    }
}
