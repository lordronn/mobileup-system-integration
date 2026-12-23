#!/usr/bin/env python3
"""AC-13 workload and outage recovery, with independent SQL correctness checks."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import platform
import random
import subprocess
import threading
import time
from uuid import uuid5, NAMESPACE_URL

from common import Stand, expect, now, poll, uid, write_json

USERS = [f"user{i:02}" for i in range(1, 17)]
OPERATORS = [f"operator{i:02}" for i in range(1, 5)]


def seed_id(index):
    return f"10000000-0000-4000-8000-{index:012}"


def fixture_owner(job):
    if job.startswith("10000000-0000-4000-8000-"):
        return f"user{(int(job[-12:])-1)%16+1:02}"
    return None


def percentiles(values):
    if not values:
        return dict(count=0, p50=None, p95=None, p99=None)
    ordered = sorted(values)
    return {"count": len(values), **{f"p{p}": round(ordered[math.ceil(len(values)*p/100)-1], 3)
                                      for p in (50, 95, 99)}}


def machine(stand):
    def command(*args):
        return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()
    ids = stand.compose("ps", "-q", capture_output=True, text=True).stdout.splitlines()
    # Explicit fields exclude environment variables and credentials.
    resources = command("docker", "inspect", "--format",
                        "{{.Name}}|{{.Image}}|{{.HostConfig.Memory}}|{{.HostConfig.NanoCpus}}", *ids)
    return {"host": platform.platform(), "architecture": platform.machine(),
            "python": platform.python_version(),
            "docker": command("docker", "version", "--format", "{{.Server.Version}}"),
            "dockerVm": command("docker", "info", "--format", "{{.NCPU}} CPUs / {{.MemTotal}} bytes"),
            "containers": resources.splitlines(),
            "postgres": stand.db("certapp", "SHOW server_version"),
            "normalExchangeParameters": {
                "backend": "backend/src/main/resources/application.properties",
                "emulatorExecution": "emulator/src/main/resources/db/migration/V1__emulator.sql: execute_after",
                "emulatorPolling": "emulator/src/main/java/ru/mobileup/emulator/EmulatorWorkers.java",
                "configuredExecutionMs": 500, "emulatorPollMs": 80, "backendPollMs": 100,
                "backendTimeoutMs": 2000, "leaseSeconds": 12, "retryBaseSeconds": 2,
                "retryCapSeconds": 60, "reconcileSeconds": 30, "workers": 8,
            },
            "backendJava": stand.compose("exec", "-T", "backend", "java", "-version",
                capture_output=True, text=True).stderr.splitlines(),
            "emulatorJava": stand.compose("exec", "-T", "emulator", "java", "-version",
                capture_output=True, text=True).stderr.splitlines()}


def check_seed(stand):
    assert stand.db("certapp", "SELECT count(*),count(DISTINCT owner_id) FROM jobs") == "5000|16"
    assert stand.db("certapp", "SELECT count(*) FROM history") == "10000"
    assert stand.db("certemu", "SELECT count(*) FROM operations") == "5000"
    assert stand.db("certemu", "SELECT count(*) FROM certificates") == "4000"
    return stand.db("certapp", "SELECT status,count(*) FROM jobs GROUP BY status ORDER BY status").splitlines()


def run_user(stand, user, seed, start, measurement_start, end, prefix):
    rng = random.Random(f"{seed}:{user}")
    operator = user in OPERATORS
    # Across 16 initiators and 4 operators the cycles target 60/25/10/5.
    mix = (["list"]*24 + ["detail"]*6 + ["action"]*10 if operator
           else ["list"]*24 + ["detail"]*11 + ["create"]*5)
    samples = []
    ordinal = 0
    while time.monotonic() < start:
        time.sleep(.01)
    while time.monotonic() < end:
        rng.shuffle(mix)
        for category in mix:
            began = time.monotonic()
            if began >= end:
                return samples
            ordinal += 1
            index = rng.randint(1, 5000) if operator else int(user[-2:])+16*rng.randint(0, 311)
            # For user01..user08 index 4993..5000 exists; the chosen range stays valid for all.
            job = seed_id(index)
            path, method, payload = "", "GET", None
            if category == "create":
                path, method = "/jobs", "POST"
                intent = str(uuid5(NAMESPACE_URL, f"{prefix}/{user}/{ordinal}"))
                payload = dict(requestId=intent, recipient=f"{prefix}-{user}-{ordinal}",
                               type="Участие", parentId=None)
            elif category == "action":
                path, method, payload = f"/ops/jobs/{job}/reconcile", "POST", {}
            elif category == "detail":
                path = ("/ops/jobs/" if operator else "/jobs/") + job
            else:
                endpoint = "/ops/jobs" if operator else rng.choice(["/jobs", "/report"])
                if rng.random() < .25:
                    path = endpoint + "?q=" + job
                elif endpoint == "/report":
                    path = endpoint + f"?page={rng.randrange(4)}&size=20"
                else:
                    path = endpoint + f"?status={rng.choice(['ISSUED','REJECTED'])}&page={rng.randrange(4)}&size=20"
            sample = {"user": user, "phase": "measurement" if began >= measurement_start else "warmup",
                      "category": category, "offsetSeconds": round(began-start, 3)}
            try:
                status, body = stand.app(path, user, method, payload)
                sample["status"] = status
                if category == "create" and status == 201:
                    sample["job"] = body["id"]
                if category == "detail" and status == 200:
                    sample["visibleIds"] = [body["job"]["id"]]
                if category == "list" and status == 200:
                    sample["visibleIds"] = [item["id"] for item in body["items"]]
                expected = {"list": (200,), "detail": (200,), "create": (201,), "action": (202,409)}
                sample["expected"] = status in expected[category]
                if category == "action" and status == 409:
                    sample["expected"] = isinstance(body, dict) and body.get("code") == "CONFLICT"
                    sample["expectedConflict"] = sample["expected"]
                elif category == "action" and status == 202:
                    sample["expected"] = isinstance(body, dict) and body.get("jobId") == job
            except Exception as error:
                sample.update(status=type(error).__name__, expected=False)
            sample["elapsedMs"] = round((time.monotonic()-began)*1000, 3)
            samples.append(sample)
            time.sleep(min(rng.uniform(1, 3), max(0, end-time.monotonic())))
    return samples


def queue(stand):
    return int(stand.db("certapp", "SELECT count(*) FROM jobs WHERE status IN ('QUEUED','ACCEPTED')"))


def observe_queue(stand, start, end, stop, samples):
    while not stop.is_set():
        try:
            samples.append({"offsetSeconds": round(time.monotonic()-start, 3), "outstanding": queue(stand)})
        except Exception as exc:
            samples.append({"offsetSeconds": round(time.monotonic()-start, 3), "error": type(exc).__name__})
        stop.wait(10)


def rows(stand, prefix):
    app = stand.db("certapp", f"""SELECT id,owner_id,status,coalesce(certificate_number,''),
        coalesce(extract(epoch FROM issued_at)::text,''),
        coalesce(extract(epoch FROM completed_at-created_at)::text,'')
        FROM jobs WHERE recipient LIKE '{prefix}-%' ORDER BY id""")
    emu = stand.db("certemu", f"""SELECT o.id,o.status,coalesce(c.number,''),
        coalesce(extract(epoch FROM c.issued_at)::text,'')
        FROM operations o LEFT JOIN certificates c ON c.operation_id=o.id
        WHERE o.recipient LIKE '{prefix}-%' ORDER BY o.id""")
    return ({row[0]: row[1:] for row in (line.split("|") for line in app.splitlines())},
            {row[0]: row[1:] for row in (line.split("|") for line in emu.splitlines())})


def correctness(stand, prefix, samples):
    app, emu = rows(stand, prefix)
    successful = {sample["job"]: sample["user"] for sample in samples if "job" in sample}
    lost = sorted(set(successful)-set(app))
    # Include rows accepted despite a lost HTTP response in the drain and identity checks.
    unconfirmed = sorted(set(app)-set(successful))
    pending = [job for job, row in app.items() if row[1] != "ISSUED"]
    mismatches = [job for job, row in app.items() if emu.get(job) != row[1:4]]
    orphans = sorted(set(emu)-set(app))
    leakage = []
    for sample in samples:
        user = sample["user"]
        if user in OPERATORS:
            continue
        for job in sample.get("visibleIds", []):
            owner = fixture_owner(job) or (app[job][0] if job in app else None)
            if owner != user:
                leakage.append([user, job])
    for job, owner in successful.items():
        if job in app and app[job][0] != owner:
            leakage.append([owner, job])
    negative_probes = []
    for i, user in enumerate(USERS):
        foreign = seed_id((i+1)%16+1)
        detail = stand.app("/jobs/"+foreign, user)[0]
        listing = stand.app("/jobs?q="+foreign, user)
        report = stand.app("/report?q="+foreign, user)
        denied = detail == 404 and listing[0] == report[0] == 200 and listing[1]["total"] == report[1]["total"] == 0
        negative_probes.append({"user": user, "denied": denied})
        if not denied:
            leakage.append([user, foreign])
    measurement_jobs = {sample["job"] for sample in samples if sample["phase"] == "measurement" and "job" in sample}
    latencies = [float(row[4])*1000 for job, row in app.items() if job in measurement_jobs and row[4]]
    cert_count = sum(row[1] != "" for row in emu.values())
    numbers = [row[1] for row in emu.values() if row[1]]
    return dict(acknowledged=len(successful), actualJobs=len(app), unconfirmedHttp=unconfirmed,
                lostJobs=lost, pendingJobs=pending, externalOperations=len(emu),
                externalCertificates=cert_count, duplicateCertificates=len(numbers)-len(set(numbers)),
                mismatchedResults=mismatches, orphanOperations=orphans, accessViolations=leakage,
                negativeProbes=negative_probes, resultLatencyMs=percentiles(latencies))


def normal(stand, args):
    initial = check_seed(stand)
    environment = machine(stand)
    prefix = f"load-{args.seed}-{uid()[:8]}"
    for user in USERS+OPERATORS:
        stand.login(user)
    start = time.monotonic()+1
    measure = start+args.warmup
    end = measure+args.duration
    queue_samples = []
    stop = threading.Event()
    sampler = threading.Thread(target=observe_queue, args=(stand, start, end, stop, queue_samples), daemon=True)
    sampler.start()
    try:
        with ThreadPoolExecutor(20) as pool:
            tasks = [pool.submit(run_user, stand, user, args.seed, start, measure, end, prefix)
                     for user in USERS+OPERATORS]
            samples = [sample for task in tasks for sample in task.result()]
        deadline = end+60
        while queue(stand) and time.monotonic() < deadline:
            time.sleep(.5)
        drained = queue(stand) == 0 and time.monotonic() <= deadline
        drain_seconds = round(max(0, time.monotonic()-end), 3)
    finally:
        stop.set()
        sampler.join()
    measured = [sample for sample in samples if sample["phase"] == "measurement"]
    counts = Counter(sample["category"] for sample in measured)
    mix = {category: round(100*counts[category]/max(1, len(measured)), 2)
           for category in ("list","detail","create","action")}
    unexpected = [sample for sample in measured if not sample["expected"]]
    errors = Counter(str(sample["status"]) for sample in unexpected)
    statuses = Counter(str(sample["status"]) for sample in measured)
    read = percentiles([s["elapsedMs"] for s in measured if s["category"] in ("list","detail")])
    create = percentiles([s["elapsedMs"] for s in measured if s["category"] == "create"])
    action = percentiles([s["elapsedMs"] for s in measured if s["category"] == "action"])
    post = correctness(stand, prefix, samples)
    fraction = len(unexpected)/max(1, len(measured))
    external_times = stand.db("certemu", f"""SELECT extract(epoch FROM c.issued_at-o.accepted_at)*1000
        FROM operations o JOIN certificates c ON c.operation_id=o.id WHERE o.recipient LIKE '{prefix}-%'""")
    external_ms = [float(value) for value in external_times.splitlines()]
    limits = {"readP95": read["count"]>0 and read["p95"]<=500,
              "createP95": create["count"]>0 and create["p95"]<=1000,
              "actionP95": action["count"]>0 and action["p95"]<=1000,
              "acceptedOperatorCommands": any(s["category"]=="action" and s["status"]==202 and s["expected"] for s in measured),
              "unexpectedHttp": fraction<.005,
              "resultP95": post["resultLatencyMs"]["count"]>0 and post["resultLatencyMs"]["p95"]<=5000,
              "drainWithin60s": drained,
              "zeroLossDuplicatesAccess": not any(post[key] for key in
                ("lostJobs","pendingJobs","duplicateCertificates","mismatchedResults","orphanOperations","accessViolations"))
                and post["externalCertificates"] == post["actualJobs"] == post["externalOperations"]}
    write_json(args.out.with_suffix(".requests.json"), samples)
    return dict(mode="normal", smoke=args.smoke, prefix=prefix, seed=args.seed, warmupSeconds=args.warmup,
                measurementSeconds=args.duration, users=20, initialStatuses=initial, environment=environment,
                counts=counts, measuredMixPercent=mix, intendedMixPercent=dict(list=60,detail=25,create=10,action=5),
                statuses=statuses, unexpectedStatusCounts=errors, unexpectedFraction=fraction,
                measuredRequests=len(measured), requestsPerSecond=round(len(measured)/args.duration, 3),
                expectedConflictCount=sum(bool(s.get("expectedConflict")) for s in measured), warmupRequests=len(samples)-len(measured),
                latencyMs=dict(read=read, create=create, action=action),
                externalExecutionMs=percentiles(external_ms), queueSamples=queue_samples, drainSeconds=drain_seconds, correctness=post, limits=limits,
                passed=all(limits.values()))


def recovery(stand, args):
    environment = machine(stand)
    prefix = f"outage-{args.seed}-{uid()[:8]}"
    for user in USERS+OPERATORS[:4]:
        stand.login(user)
    stand.compose("stop", "emulator", capture_output=True)
    down_started = time.monotonic()
    samples = []
    try:
        def submit(index):
            user = USERS[index%16]
            response = stand.app("/jobs", user, "POST", dict(requestId=uid(),
                    recipient=f"{prefix}-{index}", type="Обучение", parentId=None))
            job = expect(response, 201)
            return dict(user=user, job=job["id"], phase="measurement")
        with ThreadPoolExecutor(20) as pool:
            samples = list(pool.map(submit, range(20)))
        elapsed = time.monotonic()-down_started
        time.sleep(max(0, args.outage-elapsed))
        accepted, external = rows(stand, prefix)
        down_seconds = time.monotonic()-down_started
        queued = sum(row[1] == "QUEUED" for row in accepted.values())
    finally:
        stand.compose("up", "-d", "--no-deps", "emulator", capture_output=True)
        stand.ready()
    restored = time.monotonic()
    def completed():
        return stand.db("certapp", f"SELECT count(*) FROM jobs WHERE recipient LIKE '{prefix}-%' AND status='ISSUED'") == "20"
    try:
        poll(completed, "20 outage jobs recovered", timeout=120, interval=.5)
        within120 = True
    except AssertionError:
        within120 = False
    recovery_seconds = round(time.monotonic()-restored, 3)
    # No owner probes against fixed seed IDs are meaningful on a fresh empty recovery stand.
    app, emu = rows(stand, prefix)
    post = correctness_outage(app, emu, samples)
    limits = dict(outageDuration=down_seconds >= args.outage, twentyQueued=queued==20 and len(accepted)==20 and not external,
                  recoveredWithin120=within120 and recovery_seconds<=120,
                  externalEffect=post["actualJobs"]==post["certificates"]==20 and not post["violations"])
    return dict(mode="recovery", smoke=args.smoke, environment=environment, prefix=prefix,
                outageSeconds=round(down_seconds,3), queuedAtRestore=queued, beforeRestoreExternal=len(external),
                recoverySeconds=recovery_seconds, correctness=post, limits=limits, passed=all(limits.values()))


def correctness_outage(app, emu, samples):
    expected = {sample["job"]: sample["user"] for sample in samples}
    violations = sorted(set(expected)^set(app) | set(app)^set(emu))
    for job, row in app.items():
        if row[0] != expected.get(job) or row[1] != "ISSUED" or emu.get(job) != row[1:4]:
            violations.append(job)
    numbers = [row[1] for row in emu.values() if row[1]]
    if len(set(numbers)) != len(numbers):
        violations.append("duplicate certificate number")
    return dict(actualJobs=len(app), certificates=len(numbers), operations=len(emu),
                violations=violations, jobs=sorted(expected))


def aggregate(args):
    source = [json.loads(p.read_text()) for p in args.reports]
    normal_runs = [r for r in source if r.get("mode") == "normal"]
    recovery_runs = [r for r in source if r.get("mode") == "recovery"]
    independent = len({r.get("stand") for r in source}) == 4 and len({r.get("prefix") for r in source}) == 4
    passed = (len(normal_runs)==3 and len(recovery_runs)==1 and independent and
              all(r.get("passed") and not r.get("smoke") for r in source) and
              all(r["warmupSeconds"]==60 and r["measurementSeconds"]==300 for r in normal_runs)
              and recovery_runs[0]["outageSeconds"]>=60)
    write_json(args.out, dict(check="load-5000-20", passed=passed, runs=source,
                              reportPaths=[str(p) for p in args.reports]))
    return int(not passed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="mode", required=True)
    for mode in ("normal", "recovery"):
        group = actions.add_parser(mode)
        group.add_argument("--stand", required=True)
        group.add_argument("--out", type=Path, required=True)
        group.add_argument("--seed", type=int, default=9123)
        group.add_argument("--smoke", action="store_true")
        group.add_argument("--warmup", type=int, default=60)
        group.add_argument("--duration", type=int, default=300)
        group.add_argument("--outage", type=int, default=60)
    summary = actions.add_parser("aggregate")
    summary.add_argument("--out", type=Path, required=True)
    summary.add_argument("reports", nargs=4, type=Path)
    args = parser.parse_args()
    if args.out.exists() or (args.mode=="normal" and args.out.with_suffix(".requests.json").exists()):
        parser.error("Choose a fresh output file; existing evidence is preserved.")
    if args.mode == "aggregate":
        return aggregate(args)
    if not args.stand.startswith("load-") or args.stand == "load-":
        parser.error("Only an isolated load-<suffix> stand is allowed")
    if not args.smoke and (args.warmup, args.duration, args.outage) != (60, 300, 60):
        parser.error("The formal profile is fixed. Use --smoke for preliminary shorter runs.")
    if min(args.warmup, args.duration, args.outage) <= 0:
        parser.error("Durations must be positive.")
    stand = Stand(args.stand)
    stand.ready()
    started = now().isoformat()
    try:
        result = normal(stand,args) if args.mode == "normal" else recovery(stand,args)
        result.update(stand=args.stand, startedAt=started, finishedAt=now().isoformat())
    except Exception as exc:
        import traceback
        result = dict(mode=args.mode, stand=args.stand, smoke=args.smoke, passed=False,
                      startedAt=started, finishedAt=now().isoformat(), error=traceback.format_exc())
    finally:
        try:
            stand.logout()
        except Exception:
            pass
    write_json(args.out, result)
    print(args.mode, "PASS" if result["passed"] else "FAIL", args.out, flush=True)
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
