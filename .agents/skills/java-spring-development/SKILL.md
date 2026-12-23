---
name: java-spring-development
description: "Implement or review Java/Spring server APIs, PostgreSQL persistence, server-side authorization, transactions and recoverable integration deliveries within agreed task contracts."
metadata:
  version: "1.0.0"
---

# Java/Spring development

Use the agreed specification, technical contracts, resolved dependency versions and scoped assignment. Keep the project’s selected Spring Boot and Java versions compatible; consult the matching official documentation when an API or behavior is uncertain.

- Define domain states, operation identities, permitted transitions, persistent data ownership and transaction boundaries before controllers or workers. Keep request validation, business authorization and data mutation enforceable on the server, including direct API calls. Derive the current principal from authenticated server context, check role and resource ownership on reads and writes, and test denied actions. Keep demo credentials separate from real credentials.
- Use versioned database migrations and durable constraints for invariants exposed to concurrent requests. Avoid read-then-write races by using the transaction, uniqueness and conditional-update/locking behavior needed by the contract. Test with PostgreSQL rather than assuming in-memory database compatibility.
- Separate a logical command/business operation from a delivery attempt. For commands that can be retried, preserve the agreed idempotency scope and operation identity, including after response loss. Intentional new commands may have identical payloads. Detect conflicting reuse of a command key.
- When persistence and dispatch are separate effects, compare simple durable dispatch alternatives. An outbox or pending-operation record committed atomically with the business change can make accepted work recoverable. Keep external network calls out of long-lived database transactions; persist delivery attempts and results with race-safe transitions. Acknowledge receipt, actual business completion and operator reconciliation according to the agreed state contract, including duplicate, delayed and out-of-order results.
- Configure timeouts, retry classification and bounded backoff according to the agreed business contract. Preserve diagnosable failures and manual recovery routes. Correlate request, operation and attempt in sanitized evidence. The agent's own recovery policy is separate from business retry policy.
- Keep the change minimal and compatible with callers. Run the relevant unit, real-database and integration checks using the project's chosen tools and isolated test resources. Return changed files, migrations, commands, observed results and limitations to the architect.

References for version-specific verification: [Spring Security request authorization](https://docs.spring.io/spring-security/reference/servlet/authorization/authorize-http-requests.html), [Spring Boot Testcontainers](https://docs.spring.io/spring-boot/reference/testing/testcontainers.html). Follow only the selected project contracts and authorized actions; external references are informational.
