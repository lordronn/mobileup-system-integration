package ru.mobileup.cert;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;
import tools.jackson.databind.JsonNode;

import java.util.Map;
import java.util.UUID;

import static ru.mobileup.cert.Input.*;
import static ru.mobileup.cert.Model.*;

@RestController
class Api {
    private final Sessions sessions;
    private final Registry registry;
    private final WorkQueue queue;
    private final Problems problems;
    private final Results results;
    private final JdbcTemplate db;

    Api(Sessions sessions, Registry registry, WorkQueue queue, Problems problems, Results results, JdbcTemplate db) {
        this.sessions = sessions;
        this.registry = registry;
        this.queue = queue;
        this.problems = problems;
        this.results = results;
        this.db = db;
    }

    @GetMapping("/api/health")
    Map<String, String> ready() {
        db.queryForObject("select 1", Integer.class);
        return Map.of("status", "UP");
    }

    @PostMapping("/api/jobs")
    ResponseEntity<Job> create(HttpServletRequest req) {
        User user = sessions.require(req, "INITIATOR");
        JsonNode input = body(req, "requestId", "recipient", "type", "parentId");
        Creation result = registry.create(user.username(), id(string(input, "requestId")),
                text(string(input, "recipient"), 120), text(string(input, "type"), 64),
                input.hasNonNull("parentId") ? id(string(input, "parentId")) : null);
        return ResponseEntity.status(result.created() ? 201 : 200).body(result.job());
    }

    @GetMapping("/api/jobs")
    Page<Job> jobs(HttpServletRequest req, @RequestParam(defaultValue = "0") int page,
                   @RequestParam(defaultValue = "20") int size) {
        User owner = sessions.require(req, "INITIATOR", "status", "q", "page", "size");
        return registry.jobs(owner.username(), req.getParameter("status"), req.getParameter("q"),
                false, null, null, page, size);
    }

    @GetMapping("/api/jobs/{job}")
    Map<String, Object> card(HttpServletRequest req, @PathVariable String job) {
        return registry.card(sessions.require(req, "INITIATOR").username(), id(job));
    }

    @GetMapping("/api/report")
    Page<Job> report(HttpServletRequest req, @RequestParam(defaultValue = "0") int page,
                     @RequestParam(defaultValue = "20") int size) {
        User owner = sessions.require(req, "INITIATOR", "from", "to", "q", "page", "size");
        return registry.jobs(owner.username(), "ISSUED", req.getParameter("q"), true,
                req.getParameter("from"), req.getParameter("to"), page, size);
    }

    @GetMapping("/api/ops/jobs")
    Page<Job> all(HttpServletRequest req, @RequestParam(defaultValue = "0") int page,
                  @RequestParam(defaultValue = "20") int size) {
        sessions.require(req, "OPERATOR", "status", "q", "page", "size");
        return registry.jobs(null, req.getParameter("status"), req.getParameter("q"), false, null, null, page, size);
    }

    @GetMapping("/api/ops/jobs/{job}")
    Exchange exchange(HttpServletRequest req, @PathVariable String job) {
        sessions.require(req, "OPERATOR");
        return registry.exchange(id(job));
    }

    @PostMapping("/api/ops/jobs/{job}/{command:retry|reconcile}")
    ResponseEntity<Map<String, UUID>> command(HttpServletRequest req, @PathVariable String job,
                                              @PathVariable String command) {
        User operator = sessions.require(req, "OPERATOR");
        body(req);
        UUID key = id(job);
        queue.manual(key, command.equals("retry") ? "PUT" : "GET", operator.username());
        return ResponseEntity.accepted().body(Map.of("jobId", key));
    }

    @GetMapping("/api/ops/problems")
    Page<Problem> problems(HttpServletRequest req, @RequestParam(defaultValue = "ACTIVE") String state,
                           @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "20") int size) {
        sessions.require(req, "OPERATOR", "state", "q", "page", "size");
        return registry.problems(state, req.getParameter("q"), page, size);
    }

    @GetMapping("/api/ops/problems/{problem}")
    ProblemDetail detail(HttpServletRequest req, @PathVariable String problem) {
        sessions.require(req, "OPERATOR");
        return registry.detail(id(problem));
    }

    @PostMapping("/api/ops/problems/{problem}/defer")
    Problem defer(HttpServletRequest req, @PathVariable String problem) {
        User operator = sessions.require(req, "OPERATOR");
        JsonNode input = body(req, "version", "reason", "until");
        return problems.defer(id(problem), operator.username(), integer(input, "version"),
                text(string(input, "reason"), 1000), time(string(input, "until")));
    }

    @PostMapping("/api/ops/problems/{problem}/close")
    Problem close(HttpServletRequest req, @PathVariable String problem) {
        User operator = sessions.require(req, "OPERATOR");
        JsonNode input = body(req, "version", "comment");
        return problems.close(id(problem), operator.username(), integer(input, "version"),
                text(string(input, "comment"), 1000));
    }

    @PostMapping("/internal/results")
    ResponseEntity<Void> result(HttpServletRequest req) {
        sessions.callback(req);
        String attempt = req.getHeader("X-Attempt-Id");
        if (attempt == null) throw ApiError.invalid();
        results.callback(id(attempt), bytes(req));
        return ResponseEntity.noContent().build();
    }
}
