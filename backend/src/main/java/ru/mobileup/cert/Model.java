package ru.mobileup.cert;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

final class Model {
    enum Status { QUEUED, ACCEPTED, ISSUED, REJECTED }
    record User(String username, String displayName, String role) {}
    record Certificate(String number, Instant issuedAt) {}
    record Job(UUID id, String recipient, String type, Status status, Instant createdAt,
               Instant updatedAt, UUID parentId, Certificate certificate, String rejection, boolean needsAttention) {
        boolean complete() { return status == Status.ISSUED || status == Status.REJECTED; }
        Snapshot snapshot() {
            if (status == Status.QUEUED) return null;
            return new Snapshot(id, recipient, type, complete() ? 2 : 1, status, certificate, rejection);
        }
    }
    record Snapshot(UUID operationId, String recipient, String type, int version, Status status,
                    Certificate certificate, String rejection) {}
    record Problem(UUID id, UUID jobId, String kind, String state, String reason, Instant createdAt,
                   Instant updatedAt, long version, Instant deferUntil, String deferReason, boolean canClose) {}
    record History(Instant at, String actor, String action, String message, UUID attemptId, UUID eventId) {}
    record Exchange(Job job, Snapshot external, Instant externalObservedAt, Instant checkedAt,
                    String checkOutcome, Instant nextAttemptAt, boolean canRetry, boolean canReconcile,
                    List<Problem> problems, List<History> history) {}
    record ProblemDetail(Problem problem, Exchange exchange, List<History> history) {}
    record Page<T>(List<T> items, long total, int page, int size) {}
    record Creation(Job job, boolean created) {}
    record Locked(Job job, long discrepancy, boolean blocked, Instant acceptedAt) {
        boolean canRetry() { return job.status() == Status.QUEUED && !blocked; }
    }
}
