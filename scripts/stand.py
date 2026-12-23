#!/usr/bin/env python3
"""Local launcher. Each stand owns an independent Compose project and secret file."""
import argparse
import json
import os
import re
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID, uuid5, NAMESPACE_URL

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"demo": 18080, "check": 18180, "browser": 18280, "load": 18380}
MODES = ("NORMAL", "UNAVAILABLE", "DELAY_EXECUTION", "LOSE_RESPONSE", "HOLD_CALLBACK",
         "DUPLICATE", "REVERSE", "MALFORMED", "AUTH_ERROR", "BAD_REQUEST", "CONFLICT",
         "RATE_LIMIT", "MISSING")
SECRETS = ("BOOTSTRAP_PASSWORD", "APP_DB_PASSWORD", "EMU_DB_PASSWORD", "DELIVERY_TOKEN", "CALLBACK_TOKEN",
           "ADMIN_TOKEN", "DEMO_PASSWORD")


def config_path(name):
    return ROOT / (".env" if name == "demo" else f".env.{name}")


def initialize(name, port=None):
    path = config_path(name)
    if path.exists():
        settings(name)
        return
    first = port if port is not None else PORTS[name.split("-")[0]]
    if not 1024 <= first <= 65533:
        raise SystemExit("Первый порт должен быть от 1024 до 65533")
    values = {key: secrets.token_hex(24) for key in SECRETS}
    values.update(INSTANCE_ID=secrets.token_hex(8), DEMO_PASSWORD=secrets.token_hex(6),
                  WEB_PORT=first, EMU_PORT=first + 1, APP_PORT=first + 2,
                  EMU_PROFILE="demo" if name == "demo" else "test")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        for key, value in values.items():
            print(f"{key}={value}", file=out)
    print(f"Создан {path.name}. Секреты сохраняются при последующих запусках.")


def settings(name):
    path = config_path(name)
    if not path.is_file():
        raise SystemExit(f"Сначала выполните python3 scripts/stand.py --stand {name} init")
    values = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not key or key != key.strip() or key in values:
            raise SystemExit(f"Некорректная или повторная настройка в {path.name}")
        values[key] = value
    if "INSTANCE_ID" in values and not re.fullmatch("[0-9a-f]{16}", values["INSTANCE_ID"]):
        raise SystemExit(f"Некорректный INSTANCE_ID в {path.name}")
    if not all(values.get(key) for key in SECRETS) or len({values[x] for x in SECRETS}) != len(SECRETS):
        raise SystemExit("Проверьте наличие и независимость ключей в локальной конфигурации")
    return values


def compose(name, *args, **kwargs):
    config = settings(name)
    project = "mobileup-cert" + ("" if name == "demo" else "-" + name)
    # Old configurations must still address their original database volume.
    if "INSTANCE_ID" in config:
        project += "-" + config["INSTANCE_ID"]
    command = ["docker", "compose", "--env-file", str(config_path(name)), "-p", project,
               "-f", "compose.yaml", *args]
    return subprocess.run(command, cwd=ROOT, env={**os.environ, **config}, check=True,
                          **kwargs)


def address(config, service):
    return "http://127.0.0.1:" + config[service + "_PORT"]


def request(base, path, token=None, method="GET", body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    req = Request(base + path, data=data, method=method, headers=headers)
    with urlopen(req, timeout=5) as response:
        result = response.read()
        return json.loads(result) if result and response.headers.get_content_type() == "application/json" else None


def ready(config, web=True):
    pending = [(address(config, "APP"), "/api/health"), (address(config, "EMU"), "/health")]
    if web:
        pending.append((address(config, "WEB"), "/api/health"))
    deadline = time.monotonic() + 120
    while pending and time.monotonic() < deadline:
        for base, path in list(pending):
            try:
                result = request(base, path)
                if path == "/api/health" and result != {"status": "UP"}:
                    continue
            except (URLError, TimeoutError, ConnectionError):
                continue
            pending.remove((base, path))
        if pending:
            time.sleep(1)
    if pending:
        raise SystemExit(f"Сервисы не готовы за 120 секунд: {pending}")
    print("Готово", address(config, "WEB" if web else "APP"))


def scenario(config, recipient, mode):
    request(address(config, "EMU"), "/admin/scenarios", config["ADMIN_TOKEN"], "PUT",
            {"recipient": recipient, "mode": mode})


def seed_demo(config):
    """Send sample jobs with stable keys. Do not reintroduce a resolved fault on replay."""
    api = address(config, "APP") + "/api"
    examples = [
        ("user01", "Мастерская «Клевер»", "Обучение", None),
        ("user01", "Команда «Север»", "Участие", None),
        ("user01", "Лаборатория «Вектор»", "Достижение", None),
        ("user01", "Группа «Орбита»", "Архивный", None),
        ("user02", "Студия «Маяк»", "Участие", None),
        ("user01", "Мастерская «Кварц»", "Обучение", "AUTH_ERROR"),
        ("user01", "Студия «Меридиан»", "Достижение", "DELAY_EXECUTION"),
    ]
    for user, recipient, kind, mode in examples:
        auth = request(api, "/session", method="POST",
                       body={"username": user, "password": config["DEMO_PASSWORD"]})
        token = auth["token"]
        try:
            key = str(uuid5(NAMESPACE_URL, f"mobileup/demo/v1/{user}/{recipient}"))
            if mode:
                known = request(api, "/jobs?size=100", token)
                if known["total"] < 100 and not any(job["recipient"] == recipient for job in known["items"]):
                    scenario(config, recipient, mode)
            job = request(api, "/jobs", token, "POST",
                          {"requestId": key, "recipient": recipient, "type": kind, "parentId": None})
            print(user, job["id"], recipient, kind)
        finally:
            request(api, "/session", token, "DELETE")


def stand_name(value):
    if value in PORTS or re.fullmatch("load-[a-z0-9]{1,20}", value):
        return value
    raise argparse.ArgumentTypeError("Выберите demo, check, browser, load или load-<имя>")


def sql(name, db, statement, *, role=None, **kwargs):
    """Use the selected service credentials over TCP. Pass SQL via stdin, never passwords."""
    role = role or db
    key = {"certapp": "APP_DB_PASSWORD", "certemu": "EMU_DB_PASSWORD"}[role]
    invoke = 'export PGPASSWORD="$' + key + '" PGCONNECT_TIMEOUT=5; exec psql "$@"'
    return compose(name, "exec", "-T", "db", "sh", "-ec", invoke, "sh",
                   "-XAt", "-h", "127.0.0.1", "-U", role, "-d", db, "-v", "ON_ERROR_STOP=1",
                   input=statement, text=True, capture_output=True, **kwargs).stdout.strip()


def verify_isolation(name):
    for current, other in [("certapp", "certemu"), ("certemu", "certapp")]:
        expected = f"{current}|{current}|f|f|f|f|f|f"
        row = sql(name, current, f"""
            SELECT current_database(),current_user,rolsuper,rolcreatedb,rolcreaterole,
                   rolreplication,rolbypassrls,has_database_privilege(current_user,'{other}','CONNECT')
              FROM pg_roles WHERE rolname=current_user;
        """)
        if row != expected:
            raise SystemExit(f"Неожиданные полномочия роли: {row}")
        try:
            sql(name, other, "SELECT 1", role=current)
        except subprocess.CalledProcessError as exc:
            if "permission denied for database" not in exc.stderr:
                raise
            print(f"{current} → {current}: OK. {current} → {other}: CONNECT запрещён")
        else:
            raise SystemExit("Недопустимое межбазовое подключение")


def seed_load(name):
    if not (name == "load" or name.startswith("load-")):
        raise SystemExit("Начальные 5000 заданий предназначены только для нагрузочного стенда")
    services = [("certapp", "jobs"), ("certemu", "operations")]
    for db, table in services:
        if int(sql(name, db, f"SELECT count(*) FROM {table}")):
            raise SystemExit("Для воспроизводимого прогона нужен новый пустой стенд load-<имя>")
    for db, _ in services:
        print(db, sql(name, db, "\\set app " + str(int(db == "certapp")) + "\n" +
                      (ROOT / "infra/seed-load.sql").read_text()))


def main():
    parser = argparse.ArgumentParser(description="Локальный стенд сертификатов")
    parser.add_argument("--stand", type=stand_name, default="demo")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init").add_argument("--port", type=int)
    actions.add_parser("up").add_argument("--services-only", action="store_true")
    for verb in ("ready", "credentials", "seed", "seed-load", "isolation", "stop", "release", "status"):
        actions.add_parser(verb)
    actions.add_parser("registry").add_argument("job_id", type=UUID, nargs="?")
    fault = actions.add_parser("scenario")
    fault.add_argument("recipient")
    fault.add_argument("mode", choices=MODES)
    args = parser.parse_args()
    name = args.stand
    if args.action in ("init", "up"):
        initialize(name, getattr(args, "port", None))
    conf = settings(name)
    if args.action == "up":
        services = ["backend", "emulator"] if args.services_only else []
        compose(name, "up", "-d", "--build", *services)
        ready(conf, not args.services_only)
    elif args.action == "ready":
        ready(conf)
    elif args.action == "credentials":
        print("user01 … user16, operator01 … operator04")
        print("Локальный демопароль", conf["DEMO_PASSWORD"])
    elif args.action == "seed":
        seed_demo(conf)
    elif args.action == "seed-load":
        seed_load(name)
    elif args.action == "isolation":
        verify_isolation(name)
    elif args.action == "registry":
        where = f"WHERE o.id = '{args.job_id}'" if args.job_id else ""
        print("ID задания | Получатель | Состояние | Номер | Дата | Попытки доставки")
        print(sql(name, "certemu", f"""
            SELECT o.id, o.recipient, o.status, c.number, c.issued_at,
                   (SELECT count(*) FROM requests r WHERE r.operation_id=o.id AND method='PUT')
              FROM operations o LEFT JOIN certificates c ON c.operation_id=o.id
              {where} ORDER BY o.accepted_at DESC LIMIT 20;
        """))
    elif args.action == "scenario":
        scenario(conf, args.recipient, args.mode)
        print(args.mode, args.recipient)
    elif args.action == "stop":
        compose(name, "stop")
    elif args.action == "release":
        if name == "demo":
            raise SystemExit("Для основного стенда используйте stop")
        # Test stands retain their named volume. Release the scarce Docker subnets.
        compose(name, "down")
    elif args.action == "status":
        compose(name, "ps")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        sys.exit(f"Сервис отклонил запрос {exc.code} {exc.url}")
    except (URLError, TimeoutError, ConnectionError) as exc:
        sys.exit(f"Сервис недоступен: {exc}")
