#!/usr/bin/env python3
"""Independent two-service HTTP/SQL suite. Only the isolated check stand is allowed."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from decimal import Decimal
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode

from common import Stand, expect, http, now, poll, timestamp, uid, write_json

USER = "user01"
OTHER = "user02"
OP = "operator01"
OP2 = "operator02"


class Suite:
    def __init__(self, stand):
        self.s = stand
        self.prefix = "test-" + uid()
        self.details = {}

    def recipient(self, label):
        return f"{self.prefix}-{label}"

    def payload(self, recipient, kind="Участие", key=None, parent=None):
        return dict(requestId=key or uid(), recipient=recipient, type=kind, parentId=parent)

    def create(self, label, mode=None, kind="Участие", user=USER, parent=None):
        recipient = self.recipient(label)
        if mode:
            self.s.fault(recipient, mode)
        payload = self.payload(recipient, kind, parent=parent)
        return self.s.api("/jobs", user, "POST", payload, 201)

    def detail(self, job, user=USER):
        return self.s.api("/jobs/" + job, user)

    def exchange(self, job, user=OP):
        return self.s.api("/ops/jobs/" + job, user)

    def state(self, job, status, user=USER, timeout=45):
        def inspect():
            current = self.detail(job, user)["job"]
            return current if current["status"] == status else None
        return poll(inspect, f"{job}: {status}", timeout)

    def registry(self, job):
        return self.s.db("certemu", f"SELECT number,extract(epoch FROM issued_at) FROM certificates WHERE operation_id='{job}'").splitlines()

    def issued(self, job, user=USER, timeout=45):
        final = self.state(job, "ISSUED", user, timeout)
        registry = self.registry(job)
        assert len(registry) == 1, f"{job}: certificate count {len(registry)}"
        number, epoch = registry[0].split("|")
        assert number == final["certificate"]["number"]
        assert abs(float(epoch) - timestamp(final["certificate"]["issuedAt"]).timestamp()) < .000002
        return final

    def count(self, job, method="PUT"):
        return int(self.s.db("certemu", f"SELECT count(*) FROM requests WHERE operation_id='{job}' AND method='{method}'"))

    def problem(self, job, kind=None, state="ACTIVE"):
        def inspect():
            return next((p for p in self.exchange(job)["problems"]
                         if p["state"] == state and (kind is None or p["kind"] == kind)), None)
        return poll(inspect, f"{job}: problem {kind} {state}")

    def command(self, job, command, codes=(202, 409), user=OP):
        return self.s.api(f"/ops/jobs/{job}/{command}", user, "POST", {}, codes)

    def report_ids(self, job, user=USER):
        return [item["id"] for item in self.s.api("/report?q=" + job, user)["items"]]

    def intentions(self):
        recipient = self.recipient("intention")
        payload = self.payload("  " + recipient + "  ")
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: self.s.app("/jobs", USER, "POST", payload), range(8)))
        assert sorted(code for code, _ in results) == [200]*7 + [201]
        job = results[0][1]["id"]
        assert {body["id"] for _, body in results} == {job}
        assert self.s.api("/jobs", USER, "POST", {**payload, "recipient": recipient})["id"] == job
        self.s.api("/jobs", USER, "POST", {**payload, "type": "Обучение"}, 409)
        other = self.s.api("/jobs", OTHER, "POST", payload, 201)["id"]
        second = self.s.api("/jobs", USER, "POST", {**payload, "requestId": uid()}, 201)["id"]
        assert len({job, other, second}) == 3
        expected = [(job, USER), (other, OTHER), (second, USER)]
        finals = [self.issued(j, u) for j, u in expected]
        assert len({f["certificate"]["number"] for f in finals}) == 3
        assert self.s.db("certapp", f"SELECT count(*) FROM jobs WHERE recipient='{recipient}'") == "3"
        shared_key = uid()
        race = [self.payload(self.recipient("race-a"), key=shared_key),
                self.payload(self.recipient("race-b"), key=shared_key)]
        with ThreadPoolExecutor(2) as pool:
            raced = list(pool.map(lambda item: self.s.app("/jobs", USER, "POST", item), race))
        assert sorted(code for code, _ in raced) == [201, 409]
        winner = next(body["id"] for code, body in raced if code == 201)
        self.issued(winner)
        assert self.s.db("certapp", f"SELECT count(*) FROM jobs WHERE owner_id='{USER}' AND request_id='{shared_key}'") == "1"

        # Abandon a complete HTTP request without reading its reply, then recover
        # from the same intent after independently observing the committed row.
        from http.client import HTTPConnection
        from urllib.parse import urlsplit
        import json
        lost = self.payload(self.recipient("abandoned"))
        address = urlsplit(self.s.app_base)
        connection = HTTPConnection(address.hostname, address.port, timeout=5)
        connection.request("POST", "/api/jobs", json.dumps(lost),
                           {"Content-Type": "application/json", "Authorization": "Bearer "+self.s.tokens[USER]})
        connection.close()
        persisted = poll(lambda: self.s.db("certapp", f"SELECT id FROM jobs WHERE owner_id='{USER}' AND request_id='{lost['requestId']}'"),
                         "abandoned HTTP submission committed")
        replay = self.s.api("/jobs", USER, "POST", lost)["id"]
        assert replay == persisted
        self.issued(replay)
        self.details.update(jobs=[j for j, _ in expected], certificates=3, parallel_http=[c for c, _ in results],
                            conflictingParallel=[c for c, _ in raced], recoveredAbandonedReply=replay)

    def stages_and_parent(self):
        accepted = self.create("waiting", "DELAY_EXECUTION")["id"]
        self.state(accepted, "ACCEPTED")
        assert not self.registry(accepted) and not self.report_ids(accepted)
        assert self.detail(accepted)["job"]["certificate"] is None
        self.s.fault(self.recipient("waiting"), "NORMAL")
        final = self.issued(accepted)
        assert self.report_ids(accepted) == [accepted]
        when = timestamp(final["certificate"]["issuedAt"])
        path = "/report?" + urlencode({"q": accepted, "from": (when-timedelta(seconds=1)).isoformat(),
                                       "to": (when+timedelta(seconds=1)).isoformat()})
        assert self.s.api(path)["total"] == 1
        before_issuance = "/report?" + urlencode({"q": accepted, "to": (when-timedelta(seconds=1)).isoformat()})
        assert self.s.api(before_issuance)["total"] == 0
        rejected = self.create("rejected", kind="Архивный")["id"]
        reason = self.state(rejected, "REJECTED")["rejection"]
        assert reason and not self.registry(rejected) and not self.report_ids(rejected)
        rejected2 = self.create("rejected-second", kind="Архивный")["id"]
        self.state(rejected2, "REJECTED")
        p = self.payload(self.recipient("corrected"), parent=rejected)
        child = self.s.api("/jobs", USER, "POST", p, 201)["id"]
        self.s.api("/jobs", USER, "POST", {**p, "parentId": rejected2}, 409)
        self.s.api("/jobs", OTHER, "POST", {**p, "requestId": uid()}, 404)
        self.s.api("/jobs", USER, "POST", {**p, "requestId": uid(), "parentId": accepted}, 409)
        self.issued(child)
        assert self.detail(child)["job"]["parentId"] == rejected
        assert child in self.detail(rejected)["childIds"]
        assert self.detail(rejected)["job"]["rejection"] == reason
        self.command(rejected, "retry", 409)
        self.details.update(accepted=accepted, rejected=rejected, child=child)

    def report_precision(self):
        job = self.create("report-nanoseconds")["id"]
        issued = self.issued(job)["certificate"]["issuedAt"]
        fraction = re.search(r"\.(\d{1,9})(?:Z|[+-]\d{2}:\d{2})$", issued)
        nanos = int(fraction.group(1).ljust(9, "0")) if fraction else 0
        def exact_instant(delta=0, hours=0):
            carry, subsecond = divmod(nanos+delta, 1_000_000_000)
            zoned = (timestamp(issued).replace(microsecond=0)+timedelta(seconds=carry)).astimezone(timezone(timedelta(hours=hours)))
            suffix = "+03:00" if hours == 3 else "Z"
            return zoned.strftime("%Y-%m-%dT%H:%M:%S")+f".{subsecond:09}"+suffix
        checks = [
            ("from", -1, 0, 1), ("from", 0, 0, 1), ("from", 1, 0, 0), ("from", 100, 0, 0),
            ("to", -1, 0, 0), ("to", 0, 0, 0), ("to", 1, 0, 1), ("to", 100, 0, 1),
            ("from", 0, 3, 1), ("to", 0, 3, 0), ("to", 100, 3, 1),
        ]
        observed = []
        self.details.update(job=job, issuedAt=issued, boundaries=observed)
        for parameter, delta, hours, expected in checks:
            boundary = exact_instant(delta, hours)
            count = self.s.api("/report?"+urlencode({"q":job, parameter:boundary}))["total"]
            observed.append({"parameter":parameter, "offsetNanoseconds":delta, "boundary":boundary,
                             "expectedTotal":expected,"actualTotal":count})
        assert all(row["expectedTotal"]==row["actualTotal"] for row in observed), observed

    def application_attempts(self, job, method="PUT"):
        app = self.s.db("certapp", f"""SELECT attempt_id,extract(epoch FROM at)
            FROM history WHERE job_id='{job}' AND action='{method}_STARTED' ORDER BY seq""")
        external = self.s.db("certemu", f"""SELECT attempt_id,extract(epoch FROM received_at)
            FROM requests WHERE operation_id='{job}' AND method='{method}' ORDER BY received_at""")
        at_app = dict(line.split("|", 1) for line in app.splitlines())
        at_emu = dict(line.split("|", 1) for line in external.splitlines())
        return [{"attemptId": attempt, "applicationStartedEpoch": at_app[attempt],
                 "emulatorReceivedEpoch": at_emu[attempt]} for attempt in at_app if attempt in at_emu]

    def lost_response_retry(self, manual=False):
        label = "lost-manual" if manual else "lost-auto"
        recipient = self.recipient(label)
        job = self.create(label, "LOSE_RESPONSE")["id"]
        original = poll(lambda: self.registry(job), "external issuance before app reply")
        assert self.detail(job)["job"]["status"] == "QUEUED"
        def scheduled_after_timeout():
            return self.s.db("certapp", f"""SELECT extract(epoch FROM w.due_at),h.attempt_id
                FROM work w JOIN history h ON h.job_id=w.job_id AND h.action='PUT_FAILED'
                WHERE w.job_id='{job}' AND w.action='PUT' AND w.failures=1
                  AND w.lease_id IS NULL AND w.due_at>clock_timestamp()""")
        scheduled, timeout_attempt = poll(scheduled_after_timeout, "timed-out PUT and scheduled automatic retry").split("|")
        assert self.detail(job)["job"]["status"] == "QUEUED"
        self.details.update(job=job, timedOutAttemptId=timeout_attempt, scheduledAutomaticRetryEpoch=scheduled)
        if manual:
            # The persisted auto retry already exists. A user request now races that work,
            # without a harness PUT/GET or reconciliation intervening.
            self.command(job, "retry", 202)
        result = self.issued(job)
        matched = self.application_attempts(job)
        assert len(matched) == self.count(job) == 2, matched
        assert matched[0]["attemptId"] == timeout_attempt
        assert matched[0]["attemptId"] != matched[1]["attemptId"]
        assert self.count(job, "GET") == 0
        history = self.s.db("certapp", f"""SELECT action,coalesce(attempt_id::text,''),actor
            FROM history WHERE job_id='{job}' AND action IN ('REQUESTED','PUT_FAILED','ISSUED') ORDER BY seq""")
        entries = [line.split("|") for line in history.splitlines()]
        assert ["PUT_FAILED", timeout_attempt, "Сервис"] in entries
        failed_at, diagnostic = self.s.db("certapp", f"""SELECT extract(epoch FROM at),message
            FROM history WHERE job_id='{job}' AND action='PUT_FAILED' AND attempt_id='{timeout_attempt}'""").split("|",1)
        elapsed = float(Decimal(failed_at)-Decimal(matched[0]["applicationStartedEpoch"]))
        self.details.update(timeoutElapsedSeconds=elapsed, failureDiagnostic=diagnostic)
        assert elapsed >= 1.9 and "время ожидания истекло" in diagnostic and "Повтор запланирован" in diagnostic
        assert Decimal(matched[1]["applicationStartedEpoch"]) >= Decimal(failed_at)
        assert any(row[:2] == ["ISSUED", matched[1]["attemptId"]] for row in entries)
        commands = [row for row in entries if row[0] == "REQUESTED"]
        assert len(commands) == int(manual)
        if manual:
            assert commands[0][2] == OP
        else:
            assert float(matched[1]["emulatorReceivedEpoch"]) >= float(scheduled)
        assert self.s.db("certemu", f"""SELECT count(*) FROM notifications WHERE operation_id='{job}' AND state='PENDING'""") == "1"
        assert self.registry(job) == original
        self.s.fault(recipient, "NORMAL")
        poll(lambda: self.s.db("certemu", f"""SELECT count(*) FROM notifications
              WHERE operation_id='{job}' AND state='DELIVERED'""") == "1", "held callback delivered")
        assert self.issued(job)["certificate"] == result["certificate"]
        self.details.update(applicationPutAttempts=matched, manualRequests=commands, history=entries,
                            registry=original, earlyReconciliations=0, harnessPutRequests=0)

    def automatic_retry_after_lost_response(self):
        self.lost_response_retry()

    def manual_retry_after_lost_response(self):
        self.lost_response_retry(manual=True)

    def lost_and_concurrent(self):
        recipient = self.recipient("lost")
        job = self.create("lost", "LOSE_RESPONSE")["id"]
        poll(lambda: self.registry(job), "external issuance before reply")
        original = self.registry(job)
        assert self.detail(job)["job"]["status"] != "ISSUED"
        poll(lambda: self.exchange(job)["canRetry"], "retry available")
        with ThreadPoolExecutor(8) as pool:
            tasks = [pool.submit(self.command, job, "retry" if i % 2 == 0 else "reconcile") for i in range(8)]
            for task in tasks:
                task.result()
        # If reconciliation recovers before the next PUT, explicitly exercise concurrent
        # duplicate delivery with the same stable operation ID at the service boundary.
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(lambda _: self.s.emu("/operations/" + job, "PUT",
                {"recipient": recipient, "type": "Участие"}), range(4)))
        assert all(code == 200 for code, _ in replies)
        self.issued(job)
        assert self.registry(job) == original
        attempts = self.s.db("certemu", f"SELECT count(*),count(DISTINCT attempt_id) FROM requests WHERE operation_id='{job}'")
        total, distinct = map(int, attempts.split("|"))
        assert total == distinct and total >= 5
        self.s.fault(recipient, "NORMAL")
        matched = self.application_attempts(job)
        self.details.update(job=job, allEmulatorRequests=total, applicationPutAttempts=matched,
                            directHarnessPutRequests=4, registry=original)

    def events(self):
        job = self.create("events", "HOLD_CALLBACK")["id"]
        poll(lambda: self.registry(job), "held external certificate")
        final = expect(self.s.emu("/operations/" + job), 200)
        assert final["status"] == "ISSUED"
        event = uid()
        def send(snapshot, event_id=None):
            expect(self.s.callback({"eventId": event_id or uid(), "snapshot": snapshot}), 204)
        send(final, event)
        send(final, event)
        send(final)
        old = {**final, "status": "ACCEPTED", "version": 1, "certificate": None, "rejection": None}
        send(old)
        baseline = self.issued(job)["certificate"]
        bad = {**final, "certificate": {**final["certificate"], "number": "FAKE-" + uid()}}
        send(bad, event)
        send(bad)
        send({**final, "status": "REJECTED", "version": 3, "rejection": "conflict", "certificate": None})
        self.problem(job, "CONFLICT")
        assert self.issued(job)["certificate"] == baseline
        expect(self.s.callback({"eventId": uid(), "snapshot": bad}, token=None), (401, 403))
        self.command(job, "reconcile", 202)
        self.problem(job, "CONFLICT", "RESOLVED")
        self.s.fault(self.recipient("events"), "NORMAL")
        assert self.issued(job)["certificate"] == baseline
        modes = {}
        for mode in ("DUPLICATE", "REVERSE"):
            other = self.create(mode, mode)["id"]
            self.issued(other)
            poll(lambda: self.s.db("certemu", f"SELECT count(*) FROM notifications WHERE operation_id='{other}' AND state='DELIVERED'") == "2",
                 "both actual emulator notifications delivered")
            assert self.count(other) == 1
            modes[mode] = other
        self.details.update(job=job, certificate=baseline, originalEvent=event, actualEmulatorModes=modes)

    def callback_shared_id(self):
        jobs = [self.create(f"shared-{i}", "HOLD_CALLBACK")["id"] for i in range(2)]
        for job in jobs:
            poll(lambda: self.registry(job), "external issuance")
        snapshots = [expect(self.s.emu("/operations/" + job), 200) for job in jobs]
        event = uid()
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(lambda snapshot: self.s.callback({"eventId": event, "snapshot": snapshot})[0], snapshots))
        assert codes == [204, 204]
        states = [self.detail(job)["job"]["status"] for job in jobs]
        assert states.count("ISSUED") == 1
        loser = jobs[next(i for i, state in enumerate(states) if state != "ISSUED")]
        self.problem(loser, "CONFLICT")
        for i, job in enumerate(jobs):
            self.s.fault(self.recipient(f"shared-{i}"), "NORMAL")
            self.command(job, "reconcile")
            self.issued(job)
        self.details.update(event=event, statesBeforeRecovery=states, jobs=jobs)

    def reconciliation(self):
        job = self.create("reconcile", "HOLD_CALLBACK")["id"]
        self.state(job, "ACCEPTED")
        poll(lambda: self.registry(job), "external final")
        assert self.detail(job)["job"]["status"] == "ACCEPTED"
        # Automatic reconciliation deliberately uses the normal 30 s interval.
        self.issued(job, timeout=40)
        self.s.fault(self.recipient("reconcile"), "NORMAL")
        assert self.count(job, "GET") >= 1
        # A confirmed external fact survives a failed check or contradictory NOT_FOUND.
        delayed = self.create("missing")["id"]
        self.issued(delayed)
        poll(lambda: self.s.db("certemu", f"SELECT count(*) FROM notifications WHERE operation_id='{delayed}' AND state='DELIVERED'") == "1",
             "callback completed before the observation baseline")
        self.command(delayed, "reconcile", 202)
        poll(lambda: self.exchange(delayed)["checkOutcome"] == "FOUND", "known final")
        known = self.exchange(delayed)
        self.s.fault(self.recipient("missing"), "UNAVAILABLE")
        self.command(delayed, "reconcile", 202)
        poll(lambda: self.exchange(delayed)["checkOutcome"] == "UNKNOWN", "unavailable check")
        current = self.exchange(delayed)
        assert current["external"] == known["external"]
        assert current["externalObservedAt"] == known["externalObservedAt"]
        self.s.fault(self.recipient("missing"), "MISSING")
        self.command(delayed, "reconcile", 202)
        poll(lambda: self.exchange(delayed)["checkOutcome"] == "NOT_FOUND", "known missing")
        self.problem(delayed, "CONFLICT")
        self.command(delayed, "retry", 409)
        assert self.issued(delayed)["certificate"] == known["job"]["certificate"]
        self.s.fault(self.recipient("missing"), "NORMAL")
        self.command(delayed, "reconcile")
        self.problem(delayed, "CONFLICT", "RESOLVED")
        unknown = self.create("unknown", "UNAVAILABLE")["id"]
        poll(lambda: self.count(unknown) >= 1, "failed initial PUT")
        self.command(unknown, "reconcile")
        poll(lambda: self.exchange(unknown)["checkOutcome"] == "NOT_FOUND", "unknown prior acceptance")
        self.s.fault(self.recipient("unknown"), "NORMAL")
        self.issued(unknown)
        self.details.update(automatic=job, knownMissing=delayed, unknown=unknown)

    def reconcile_rejected(self):
        job = self.create("held-rejected", "HOLD_CALLBACK", kind="Архивный")["id"]
        self.state(job, "ACCEPTED")
        poll(lambda: self.s.db("certemu", f"SELECT status FROM operations WHERE id='{job}'") == "REJECTED",
             "external business rejection while callback held")
        assert self.detail(job)["job"]["status"] == "ACCEPTED"
        assert not self.registry(job) and not self.report_ids(job)
        self.command(job, "reconcile", 202)
        rejected = self.state(job, "REJECTED")
        assert rejected["rejection"] and rejected["certificate"] is None
        assert self.exchange(job)["checkOutcome"] == "FOUND"
        matched = self.application_attempts(job, "GET")
        assert len(matched) == self.count(job, "GET") == 1
        assert self.s.db("certemu", f"SELECT count(*) FROM notifications WHERE operation_id='{job}' AND state='PENDING'") == "1"
        self.s.fault(self.recipient("held-rejected"), "NORMAL")
        poll(lambda: self.s.db("certemu", f"SELECT count(*) FROM notifications WHERE operation_id='{job}' AND state='DELIVERED'") == "1",
             "rejected callback delivered after GET")
        assert self.detail(job)["job"]["rejection"] == rejected["rejection"]
        assert not self.registry(job) and not self.report_ids(job)
        self.details.update(job=job, result="REJECTED", externalCertificates=0, applicationGetAttempts=matched,
                            callbackHeldUntilFound=True)

    def independent_problem_during_deferral(self):
        job = self.create("deferred-conflict", "UNAVAILABLE")["id"]
        delivery = self.problem(job, "DELIVERY")
        until = now()+timedelta(seconds=90)
        reason = "Независимый конфликт при отложении"
        deferred = self.s.api(f"/ops/problems/{delivery['id']}/defer", OP, "POST",
            {"version":delivery["version"],"reason":reason,"until":until.isoformat()})
        event = uid()
        expect(self.s.callback({"eventId":event, "snapshot":{"operationId":job, "version":1,
               "status":"ACCEPTED", "recipient":self.recipient("wrong-recipient"),"type":"Участие",
               "certificate":None,"rejection":None}}), 204)
        conflict = self.problem(job, "CONFLICT")
        def listed(state):
            return self.s.api(f"/ops/problems?state={state}&q={job}", OP)["items"]
        actual = self.problem(job, "DELIVERY", "DEFERRED")
        assert actual["id"] == deferred["id"]
        assert actual["deferReason"] == reason and actual["deferUntil"] == deferred["deferUntil"]
        assert [p["id"] for p in listed("ACTIVE")] == [conflict["id"]]
        assert [p["id"] for p in listed("DEFERRED")] == [delivery["id"]]
        assert self.detail(job)["job"]["status"] == "QUEUED" and not self.registry(job)
        # A fresh absent result may release delivery without closing the conflict.
        self.command(job, "reconcile", 202)
        poll(lambda: self.exchange(job)["checkOutcome"] == "NOT_FOUND", "fresh absence after conflict")
        assert self.problem(job, "CONFLICT")["id"] == conflict["id"]
        assert self.problem(job, "DELIVERY", "DEFERRED")["id"] == delivery["id"]
        self.s.fault(self.recipient("deferred-conflict"), "NORMAL")
        self.command(job, "retry")
        issued = self.issued(job)
        assert self.problem(job, "DELIVERY", "RESOLVED")["id"] == delivery["id"]
        # Recovery of delivery is independent of the conflict and cannot hide it.
        assert self.problem(job, "CONFLICT")["id"] == conflict["id"]
        assert [p["id"] for p in listed("ACTIVE")] == [conflict["id"]]
        self.command(job, "reconcile", 202)
        assert self.problem(job, "CONFLICT", "RESOLVED")["id"] == conflict["id"]
        assert not listed("ACTIVE") and not listed("DEFERRED")
        assert {p["id"] for p in listed("RESOLVED")} == {delivery["id"], conflict["id"]}
        assert self.issued(job)["certificate"] == issued["certificate"]
        self.details.update(job=job, conflictId=conflict["id"], deliveryId=delivery["id"],
                            preservedDeadline=deferred["deferUntil"], preservedReason=reason,
                            deliveryResolvedWhileConflictActive=True, bothResolved=True)

    def periodic_reconciliation(self):
        job = self.create("periodic-checks", "DELAY_EXECUTION")["id"]
        self.state(job, "ACCEPTED")
        self.details["job"] = job
        initial = self.application_attempts(job)
        assert len(initial) == 1
        def completed_automatic_checks():
            attempts = self.application_attempts(job, "GET")
            completed = self.s.db("certapp", f"""SELECT attempt_id FROM history
                WHERE job_id='{job}' AND action='CONFIRMED' AND attempt_id IS NOT NULL""").splitlines()
            checked = [attempt for attempt in attempts if attempt["attemptId"] in completed]
            return checked if len(checked) >= 2 else None
        first_two = poll(completed_automatic_checks, "two successful automatic GET from ACCEPTED", timeout=70)
        times = [Decimal(initial[0]["emulatorReceivedEpoch"])] + [
            Decimal(attempt["emulatorReceivedEpoch"]) for attempt in first_two[:2]]
        intervals = [float(end-start) for start,end in zip(times, times[1:])]
        self.details.update(applicationPutAttempt=initial[0], applicationGetAttempts=first_two,
                            intervalSeconds=intervals)
        assert len(first_two) == 2 and self.count(job, "GET") == 2
        assert all(0 < interval <= 30 for interval in intervals), intervals
        assert self.s.db("certapp", f"SELECT count(*) FROM history WHERE job_id='{job}' AND action='REQUESTED'") == "0"
        assert self.exchange(job)["checkOutcome"] == "FOUND"
        assert self.detail(job)["job"]["status"] == "ACCEPTED" and not self.registry(job)
        delay = self.problem(job, "DELAY")
        age = float(self.s.db("certapp", f"""SELECT extract(epoch FROM p.created_at-j.accepted_at)
            FROM problems p JOIN jobs j ON j.id=p.job_id WHERE p.id='{delay['id']}'"""))
        self.details.update(delayProblemId=delay["id"], delayOpenedSecondsAfterAcceptance=age)
        assert 30 <= age <= 31, age
        self.s.fault(self.recipient("periodic-checks"), "NORMAL")
        result = self.issued(job)
        assert self.problem(job, "DELAY", "RESOLVED")["id"] == delay["id"]
        assert self.count(job) == 1 and len(self.registry(job)) == 1
        self.details.update(delayResolved=True, certificate=result["certificate"])

    def incident(self):
        job = self.create("incident", "DELAY_EXECUTION")["id"]
        self.state(job, "ACCEPTED")
        before = self.detail(job)["job"]
        report_before = self.report_ids(job)
        original = set(p["id"] for p in self.s.api("/ops/problems?size=100", OP)["items"])
        expect(self.s.callback(b"{non-json"), 204)
        def find():
            return next((p for p in self.s.api("/ops/problems?size=100", OP)["items"]
                         if p["kind"] == "INBOUND" and p["id"] not in original), None)
        problem = poll(find, "new unmatchable incident")
        p = "/ops/problems/" + problem["id"] + "/close"
        data = dict(version=problem["version"], comment="Разбор тестового сообщения")
        self.s.api(p, USER, "POST", data, 403)
        self.s.api(p, OP, "POST", {**data, "comment": " "}, 400)
        closed = self.s.api(p, OP, "POST", data)
        assert closed["state"] == "RESOLVED"
        assert self.detail(job)["job"] == before and self.report_ids(job) == report_before
        history = self.s.api("/ops/problems/" + problem["id"], OP)["history"]
        assert any(data["comment"] in h["message"] for h in history)
        self.s.fault(self.recipient("incident"), "MALFORMED")
        self.issued(job)
        self.details.update(incident=problem["id"], validJob=job)

    def permissions(self):
        job = self.create("access")["id"]
        final = self.issued(job)
        self.s.api("/jobs/" + job, OTHER, codes=404)
        assert self.s.api("/jobs?q=" + job, OTHER)["total"] == 0
        assert not self.report_ids(job, OTHER)
        assert self.s.api("/report?q=" + final["certificate"]["number"], OTHER)["total"] == 0
        self.s.api("/ops/jobs/" + job, USER, codes=403)
        self.s.api("/ops/problems", USER, codes=403)
        self.command(job, "reconcile", 403, USER)
        p = self.payload(self.recipient("invalid"))
        self.s.api("/jobs", OP, "POST", p, 403)
        for extra in ({"ownerId": OTHER}, {"role": "OPERATOR"}, {"status": "ISSUED"}):
            self.s.api("/jobs", USER, "POST", {**p, **extra}, 400)
        for fields in ({"recipient": ""}, {"recipient": " "}, {"recipient": "x"*121},
                       {"type": "x"*65}, {"type": " "}, {"recipient": "x\nq"}):
            self.s.api("/jobs", USER, "POST", {**p, **fields}, 400)
        limit = self.s.api("/jobs", USER, "POST", {**p, "recipient": "x"*120, "type": "x"*64}, 201)
        self.state(limit["id"], "REJECTED")
        assert self.s.db("certapp", f"SELECT count(*) FROM jobs WHERE recipient='{p['recipient']}'") == "0"
        expect(self.s.app("/jobs", "anonymous"), 401)
        self.details.update(privateJob=job, boundaryJob=limit["id"])

    def admin_access(self, disabled=False):
        recipient = self.recipient("disabled" if disabled else "admin")
        p = {"recipient": recipient, "mode": "UNAVAILABLE"}
        path = "/admin/scenarios"
        tokens = [None, self.s.tokens.get(USER), self.s.tokens.get(OP),
                  self.s.conf["DELIVERY_TOKEN"], self.s.conf["CALLBACK_TOKEN"]]
        denied = []
        for token in tokens:
            result = http(self.s.emu_base, path, token, "PUT", p)[0]
            assert result in ((404,) if disabled else (401, 403))
            denied.append(result)
        assert self.s.db("certemu", f"SELECT count(*) FROM scenarios WHERE recipient='{recipient}'") == "0"
        valid = http(self.s.emu_base, path, self.s.conf["ADMIN_TOKEN"], "PUT", p)
        expect(valid, 404 if disabled else 204)
        if not disabled:
            job = self.create("admin")["id"]
            poll(lambda: self.count(job) >= 1, "configured unavailability")
            assert not self.registry(job)
            self.s.fault(recipient, "NORMAL")
        else:
            assert self.s.db("certemu", f"SELECT count(*) FROM scenarios WHERE recipient='{recipient}'") == "0"
            job = self.create("disabled")["id"]
        self.issued(job)
        self.details.update(denied=denied, correctKeyStatus=valid[0], job=job)

    def profile_off(self):
        self.s.compose("stop", "emulator", capture_output=True)
        container = None
        try:
            process = self.s.compose("run", "--rm", "-d", "--no-deps", "--service-ports",
                                     "--use-aliases", "-e", "SPRING_PROFILES_ACTIVE=default", "emulator",
                                     capture_output=True, text=True)
            container = process.stdout.strip().splitlines()[-1]
            assert len(container) == 64 and all(c in "0123456789abcdef" for c in container)
            self.s.ready()
            self.admin_access(disabled=True)
        finally:
            if container:
                subprocess.run(["docker", "stop", container], check=True, capture_output=True)
            self.s.compose("up", "-d", "--no-deps", "emulator", capture_output=True)
            self.s.ready()

    def permanent_and_rate(self):
        jobs = {mode: self.create(mode, mode)["id"] for mode in ("AUTH_ERROR", "BAD_REQUEST", "CONFLICT", "RATE_LIMIT")}
        for mode, job in jobs.items():
            if mode != "RATE_LIMIT":
                self.problem(job, "PROTOCOL")
        counts = {mode: self.count(job) for mode, job in jobs.items() if mode != "RATE_LIMIT"}
        assert all(count == 1 for count in counts.values())
        self.s.compose("restart", "backend", capture_output=True)
        self.s.ready()
        self.s.sessions()
        time.sleep(10)
        for mode, count in counts.items():
            job = jobs[mode]
            assert self.count(job) == count and not self.registry(job)
            self.command(job, "retry", 202)
            poll(lambda: self.count(job) == count+1, "explicit permanent retry")
            poll(lambda: self.s.db("certapp", f"SELECT count(*) FROM work WHERE job_id='{job}' AND suspended AND due_at IS NULL") == "1",
                 "permanent retry resuspended")
            self.s.fault(self.recipient(mode), "NORMAL")
            self.command(job, "retry", 202)
            self.issued(job)
        rate = jobs["RATE_LIMIT"]
        poll(lambda: self.count(rate) >= 3, "429 retries")
        gaps = self.s.db("certemu", f"""SELECT extract(epoch FROM received_at-lag(received_at) OVER (ORDER BY received_at))
            FROM requests WHERE operation_id='{rate}' AND method='PUT' ORDER BY received_at""").splitlines()
        gaps = [float(value) for value in gaps if value]
        assert gaps and min(gaps) >= 2.95, gaps
        self.s.fault(self.recipient("RATE_LIMIT"), "NORMAL")
        self.command(rate, "retry")
        self.issued(rate)
        self.details.update(jobs=jobs, blockedAttempts=counts, rateLimitGapsSeconds=gaps)

    def deferral(self):
        jobs = [self.create(f"deferral-{i}", "UNAVAILABLE")["id"] for i in range(2)]
        problems = [self.problem(job, "DELIVERY") for job in jobs]
        counts = [self.count(job) for job in jobs]
        until = now()+timedelta(seconds=30)
        def history(problem_id):
            return self.s.api(f"/ops/problems/{problem_id}", OP)["history"]
        def deferred_audit(problem_id):
            entries = [entry for entry in history(problem_id) if entry["action"] == "DEFERRED"]
            assert len(entries) == 1
            message = entries[0]["message"]
            deadline = message.split("до ", 1)[1].split(". ", 1)[0]
            assert "Тестовый срок" in message and abs((timestamp(deadline)-until).total_seconds()) < .001
        for i, problem in enumerate(problems):
            path = f"/ops/problems/{problem['id']}/defer"
            body = {"version": problem["version"], "reason": "Тестовый срок", "until": until.isoformat()}
            self.s.api(path, OP, "POST", {**body, "reason": " "}, 400)
            self.s.api(path, OP, "POST", {**body, "until": (now()-timedelta(seconds=1)).isoformat()}, 400)
            with ThreadPoolExecutor(2) as pool:
                replies = list(pool.map(lambda user: self.s.app(path, user, "POST", body), (OP, OP2)))
            assert sorted(code for code, _ in replies) == [200, 409]
            p = self.problem(jobs[i], "DELIVERY", "DEFERRED")
            assert p["id"] == problem["id"] and abs((timestamp(p["deferUntil"])-until).total_seconds()) < .001
            deferred_audit(p["id"])
        self.s.api(f"/ops/problems/{uid()}/defer", OP, "POST", body, 404)
        self.s.fault(self.recipient("deferral-1"), "NORMAL")
        self.command(jobs[1], "retry")
        self.issued(jobs[1])
        self.problem(jobs[1], "DELIVERY", "RESOLVED")
        poll(lambda: self.count(jobs[0]) > counts[0], "automatic retry during deferral")
        assert now() < until
        p = self.problem(jobs[0], "DELIVERY", "DEFERRED")
        assert p["id"] == problems[0]["id"]
        self.s.compose("restart", "backend", capture_output=True)
        self.s.ready()
        ready_at = now()
        self.s.sessions()
        if now() < until:
            p = self.problem(jobs[0], "DELIVERY", "DEFERRED")
            assert p["id"] == problems[0]["id"]
        while now() < until:
            time.sleep(.1)
        returned = poll(lambda: next((p for p in self.exchange(jobs[0])["problems"]
                                   if p["state"] == "ACTIVE" and p["id"] == problems[0]["id"]), None),
                        "active by deadline+5", timeout=5)
        assert now() <= max(until, ready_at)+timedelta(seconds=5)
        active_delivery = [p["id"] for p in self.exchange(jobs[0])["problems"]
                           if p["state"] == "ACTIVE" and p["kind"] == "DELIVERY"]
        assert active_delivery == [returned["id"]]
        if returned["deferReason"] is not None:
            assert returned["deferReason"] == "Тестовый срок"
        poll(lambda: any(h["action"] == "RETURNED" for h in history(returned["id"])),
             "expiry audit retained", timeout=5)
        deferred_audit(returned["id"])
        assert len([h for h in history(returned["id"]) if h["action"] == "RETURNED"]) == 1
        assert not [p for p in self.exchange(jobs[1])["problems"] if p["state"] == "ACTIVE"]
        deferred_audit(problems[1]["id"])
        assert not any(h["action"] == "RETURNED" for h in history(problems[1]["id"]))
        self.s.fault(self.recipient("deferral-0"), "NORMAL")
        self.command(jobs[0], "retry")
        self.issued(jobs[0])
        self.details.update(jobs=jobs, deadlines=until.isoformat(), retainedId=returned["id"])

    def lost_callback_acknowledgement(self):
        from http.client import HTTPConnection
        from urllib.parse import urlsplit
        import json

        job = self.create("callback-ack", "HOLD_CALLBACK")["id"]
        registry_before = poll(lambda: self.registry(job), "external certificate before callback")
        held = self.s.db("certemu", f"""SELECT event_id,payload FROM notifications
            WHERE operation_id='{job}' AND state='PENDING'""")
        event_id, raw = held.split("|", 1)
        event = json.loads(raw)
        assert event["eventId"] == event_id and event["snapshot"]["operationId"] == job
        assert self.detail(job)["job"]["status"] == "ACCEPTED"
        attempt_id = uid()
        address = urlsplit(self.s.app_base)
        connection = HTTPConnection(address.hostname, address.port, timeout=5)
        try:
            # Send the exact persisted notification, then intentionally abandon its
            # response. SQL proves application commit before restarting the receiver.
            connection.request("POST", "/internal/results", raw.encode(),
                {"Content-Type": "application/json", "Authorization": "Bearer "+self.s.conf["CALLBACK_TOKEN"],
                 "X-Attempt-Id": attempt_id})
            poll(lambda: self.s.db("certapp", f"""SELECT count(*) FROM events e JOIN jobs j ON j.id='{job}'
                WHERE e.event_id='{event_id}' AND j.status='ISSUED'""") == "1",
                 "callback transaction committed before acknowledgement was read")
            before = self.s.db("certapp", f"SELECT certificate_number,issued_at,completed_at FROM jobs WHERE id='{job}'")
            self.s.compose("restart", "backend", capture_output=True)
        finally:
            connection.close()  # no getresponse(): acknowledgement intentionally lost
        self.s.ready()
        self.s.sessions()
        self.s.fault(self.recipient("callback-ack"), "NORMAL")
        poll(lambda: self.s.db("certemu", f"""SELECT count(*) FROM notifications
             WHERE operation_id='{job}' AND event_id='{event_id}' AND state='DELIVERED'""") == "1",
             "sender delivered the same saved notification after receiver restart")
        duplicate_attempts = self.s.db("certapp", f"""SELECT count(DISTINCT attempt_id) FROM history
            WHERE job_id='{job}' AND event_id='{event_id}' AND action='DUPLICATE'""")
        assert int(duplicate_attempts) >= 1
        assert self.s.db("certapp", f"SELECT count(*) FROM events WHERE event_id='{event_id}'") == "1"
        assert self.s.db("certapp", f"SELECT certificate_number,issued_at,completed_at FROM jobs WHERE id='{job}'") == before
        assert self.registry(job) == registry_before
        self.issued(job)
        self.details.update(job=job, eventId=event_id, originalAttemptId=attempt_id,
                            duplicateAttempts=int(duplicate_attempts), externalRegistry=registry_before,
                            notificationState="DELIVERED", receiverCommittedBeforeRestart=True,
                            acknowledgementRead=False)

    def restart_boundaries(self):
        # Stop real external process before the application's transaction commits.
        self.s.compose("stop", "emulator", capture_output=True)
        try:
            queued = self.create("queued-before-restart")["id"]
            assert self.detail(queued)["job"]["status"] == "QUEUED"
            assert self.s.db("certapp", f"SELECT count(*) FROM work WHERE job_id='{queued}'") == "1"
            self.s.compose("restart", "backend", capture_output=True)
        finally:
            self.s.compose("up", "-d", "--no-deps", "emulator", capture_output=True)
            self.s.ready()
            self.s.sessions()
        self.command(queued, "retry")
        self.issued(queued)

        accepted = self.create("restart-accepted", "DELAY_EXECUTION")["id"]
        self.state(accepted, "ACCEPTED")
        assert not self.registry(accepted)
        self.s.compose("restart", "emulator", capture_output=True)
        self.s.ready()
        assert not self.registry(accepted)
        self.s.fault(self.recipient("restart-accepted"), "NORMAL")
        self.issued(accepted)

        held = self.create("restart-held", "LOSE_RESPONSE")["id"]
        poll(lambda: self.registry(held), "external commit during in-flight claim")
        assert self.s.db("certapp", f"SELECT count(*) FROM history WHERE job_id='{held}' AND action='PUT_STARTED'") != "0"
        original = self.registry(held)
        self.s.compose("kill", "-s", "SIGKILL", "backend", capture_output=True)
        self.s.compose("up", "-d", "--no-deps", "backend", capture_output=True)
        self.s.ready()
        self.s.sessions()
        self.s.fault(self.recipient("restart-held"), "NORMAL")
        self.issued(held, timeout=60)
        assert self.registry(held) == original

        # Database unavailability cannot be reported as acceptance.
        pending = self.payload(self.recipient("db-down"))
        self.s.compose("stop", "db", capture_output=True)
        try:
            try:
                code, _ = self.s.app("/jobs", USER, "POST", pending)
            except (TimeoutError, ConnectionError, OSError):
                code = "transport"
            assert code not in (200, 201, 202)
        finally:
            self.s.compose("up", "-d", "db", capture_output=True)
            self.s.ready()
            self.s.sessions()
        replica = self.s.api("/jobs", USER, "POST", pending, 201)["id"]
        self.issued(replica)
        assert self.registry(held) == original
        self.details.update(jobs=[queued, accepted, held, replica], unavailableResponse=code,
                            certificateAfterRestart=original)


CASES = {
    "intentions": ("AC-01 B-01 B-02", "real-exchange concurrency"),
    "stages_and_parent": ("AC-02 AC-07 B-01 B-02 B-07", "real-exchange access-control"),
    "report_precision": ("AC-02", "real-exchange"),
    "automatic_retry_after_lost_response": ("AC-03 AC-11 B-03", "real-exchange failure-recovery concurrency"),
    "manual_retry_after_lost_response": ("AC-03 AC-11 B-03", "real-exchange failure-recovery concurrency"),
    "lost_and_concurrent": ("AC-03 AC-11 B-03", "real-exchange concurrency"),
    "events": ("AC-04 AC-09 B-03 B-04", "real-exchange concurrency access-control"),
    "callback_shared_id": ("AC-04 AC-11 B-04", "concurrency"),
    "reconciliation": ("AC-09 B-08", "real-exchange failure-recovery"),
    "reconcile_rejected": ("AC-09 B-08", "real-exchange failure-recovery"),
    "independent_problem_during_deferral": ("AC-08 AC-11 B-09", "failure-recovery concurrency"),
    "incident": ("AC-06 AC-10 B-10", "real-exchange access-control"),
    "permissions": ("AC-10 B-11", "access-control"),
    "admin_access": ("AC-15 B-11", "access-control"),
    "periodic_reconciliation": ("AC-09 B-08", "real-exchange failure-recovery"),
    "profile_off": ("AC-15", "access-control"),
    "permanent_and_rate": ("AC-06 AC-05 B-06 B-07 B-12", "failure-recovery"),
    "deferral": ("AC-08 AC-11 B-09 B-12", "failure-recovery concurrency"),
    "restart_boundaries": ("AC-05 AC-11 B-02 B-05 B-11 B-12", "failure-recovery"),
    "lost_callback_acknowledgement": ("AC-04 AC-05 AC-11 B-05", "real-exchange failure-recovery concurrency"),
}


def main():
    import traceback
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stand", choices=["check"], default="check")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=list(CASES), help="Preliminary targeted checks only")
    args = parser.parse_args()
    check_groups = ("test-coverage", "real-exchange", "failure-recovery", "concurrency", "access-control")
    args.out.mkdir(parents=True, exist_ok=True)
    if any((args.out / (group+".json")).exists() for group in (*check_groups, "progress")):
        parser.error("Choose a fresh output directory; existing evidence is preserved.")
    write_json(args.out / "progress.json", [])
    stand = Stand(args.stand)
    invocation = uid()
    start = now()
    stand.ready()
    stand.sessions()
    records = []
    def run_case(name):
        criteria, case_groups = CASES[name]
        suite = Suite(stand)
        began = time.monotonic()
        result = dict(case=name, criteria=criteria.split(), checks=case_groups.split(),
                      fixturePrefix=suite.prefix, startedAt=now().isoformat())
        try:
            getattr(suite, name)()
            result["passed"] = True
        except Exception:
            result.update(passed=False, error=traceback.format_exc())
        result.update(durationSeconds=round(time.monotonic()-began, 3), observations=suite.details)
        return result

    selected_cases = [name for name in CASES if not args.cases or name in args.cases]
    # The prolonged delayed operation runs alongside earlier read/exchange cases.
    # Join it before profile_off and later restart cases; never overlap a restart.
    with ThreadPoolExecutor(1) as pool:
        periodic = (pool.submit(run_case, "periodic_reconciliation")
                    if "periodic_reconciliation" in selected_cases else None)
        for name in selected_cases:
            result = periodic.result() if name == "periodic_reconciliation" else run_case(name)
            records.append(result)
            print(name, "PASS" if result["passed"] else "FAIL", flush=True)
            if not result["passed"]:
                print(result["error"], flush=True)
            write_json(args.out / "progress.json", records, exclusive=False)
    try:
        stand.logout()
    except Exception:
        pass  # local demo sessions expire; logout is outside test criteria
    summary = dict(invocationId=invocation, stand=args.stand, startedAt=start.isoformat(),
                   finishedAt=now().isoformat(), targeted=bool(args.cases))
    for group in check_groups:
        selected = [r for r in records if group == "test-coverage" or group in r["checks"]]
        required = [name for name, (_, groups) in CASES.items() if group == "test-coverage" or group in groups.split()]
        write_json(args.out / f"{group}.json", {**summary, "check": group, "expectedCases": required,
                   "passed": len(selected)==len(required) and all(r["passed"] for r in selected), "cases": selected})
    return int(not all(record["passed"] for record in records))


if __name__ == "__main__":
    raise SystemExit(main())
