---
name: integration-verification
description: "Plan or carry out independent, reproducible verification of application-to-service exchange using real databases, a separate stateful emulator, fault scenarios, concurrency, browser flows and evidence."
metadata:
  version: "1.0.0"
---

# Integration verification

Start with the approved acceptance matrix, API and state-transition contracts, expected service boundaries, selected tools and authorized isolated test environment. Establish the tested revision, runtime versions, commands, test identities, dataset and reset/restart procedure.

- Separate fast rule tests from real HTTP/database integration tests and live browser verification. Use an actual PostgreSQL instance (for example Spring Boot with Testcontainers, if selected). Verify migrated constraints, transactions, authorization through direct API calls, and concurrent effects. Mocks may supplement these checks but cannot establish real exchange or durability.
- For an integration scenario, drive the public application interface against the separately running emulator. Collect independent evidence from each system, including actual execution count and operation identity. Report internal status and external effects as distinct observations.
- Exercise the contract's risky boundaries: repeat submit vs distinct same-payload commands; concurrent retries; lost response after execution; duplicated, delayed, reordered or malformed results; permanent and temporary failures; restart with accepted work or unresolved delivery; reconciliation and denied role/ownership actions. Check the durable outcomes and subsequent recovery. Inject faults into the authorized local fixture only.
- For the live UI, verify the result of an operation and its evidence, uncertain/pending/error views, role flows, keyboard and focus, accessible status presentation, and adaptive display on phone, tablet and desktop in the agreed Chrome/Chromium environment. Save and actually inspect screenshots. Record what was observed.
- Run the agreed load profile with documented seed, concurrency, warm-up, duration, operation mix and reproducible environment. Report observed latency distributions, errors and throughput, together with post-run correctness and outstanding work; compare with the agreed criteria. Do not invent measurements or silently drop failed requests.
- Return commands, revision, fixture identity, expected vs actual results, failures, blocked/skipped checks and sanitized artifact links. Indicate whether evidence is automated or observed manually. Preserve only authorized artifacts, exclude credentials/session tokens and retain task-to-evidence traceability. Cleanup only resources with verified ownership in the assigned environment.

References: [Spring Boot Testcontainers](https://docs.spring.io/spring-boot/reference/testing/testcontainers.html), [Playwright](https://playwright.dev/docs/intro). These describe available tools, without granting permission to acquire or invoke them outside the agreed scope.
