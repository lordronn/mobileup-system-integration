package ru.mobileup.emulator;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

@Repository
class NotificationStore {
    private final JdbcTemplate db;

    NotificationStore(JdbcTemplate db) {
        this.db = db;
    }

    @Transactional
    public List<Delivery> claim(int limit) {
        List<Delivery> result = db.query("""
                SELECT n.id, n.payload, n.attempts
                  FROM notifications n JOIN operations o ON o.id = n.operation_id
                  LEFT JOIN scenarios s ON s.recipient = o.recipient
                 WHERE n.state = 'PENDING' AND n.next_attempt_at <= now()
                   AND (n.lease_until IS NULL OR n.lease_until <= now())
                   AND coalesce(s.mode, 'NORMAL') NOT IN ('HOLD_CALLBACK', 'LOSE_RESPONSE')
                   AND NOT EXISTS (
                     SELECT 1 FROM notifications p
                      WHERE p.operation_id = n.operation_id AND p.step < n.step AND p.state = 'PENDING'
                   )
                 ORDER BY n.next_attempt_at, n.id
                 LIMIT ? FOR UPDATE OF n SKIP LOCKED
                """, (rs, row) -> new Delivery(rs.getLong("id"), UUID.randomUUID(),
                rs.getString("payload"), rs.getInt("attempts") + 1), limit);
        for (Delivery delivery : result) {
            db.update("""
                    UPDATE notifications SET lease_id = ?, lease_until = now() + interval '10 seconds',
                           attempts = ?, last_attempt_at = now()
                     WHERE id = ?
                    """, delivery.attemptId(), delivery.attemptNumber(), delivery.notificationId());
            db.update("INSERT INTO notification_attempts(attempt_id, notification_id) VALUES (?, ?)",
                    delivery.attemptId(), delivery.notificationId());
        }
        return result;
    }

    @Transactional
    public void finish(Delivery delivery, Integer status, String diagnostic, String state, Instant next) {
        db.update("""
                UPDATE notification_attempts SET finished_at = now(), http_status = ?, diagnostic = ?
                 WHERE attempt_id = ?
                """, status, diagnostic, delivery.attemptId());
        db.update("""
                UPDATE notifications SET state = ?, last_http_status = ?, diagnostic = ?,
                       next_attempt_at = ?, lease_id = NULL, lease_until = NULL
                 WHERE id = ? AND state = 'PENDING' AND lease_id = ?
                """, state, status, diagnostic, OffsetDateTime.ofInstant(next, ZoneOffset.UTC),
                delivery.notificationId(), delivery.attemptId());
    }

    record Delivery(long notificationId, UUID attemptId, String body, int attemptNumber) {}
}
