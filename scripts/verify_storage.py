#!/usr/bin/env python3
"""Verify database privileges and a retained issuance across a shared PG restart."""
import argparse
import time
from uuid import uuid4

from stand import address, compose, ready, request, settings, sql, stand_name, verify_isolation


def check(name):
    if not name.startswith("load-"):
        raise SystemExit("Используйте отдельный стенд load-<имя>. Проверка перезапускает только его БД.")
    config = settings(name)
    ready(config, web=False)
    verify_isolation(name)
    api = address(config, "APP") + "/api"

    def login():
        return request(api, "/session", method="POST", body={
            "username": "user16", "password": config["DEMO_PASSWORD"]})["token"]

    body = {"requestId": str(uuid4()), "recipient": "Контроль сохранности " + str(uuid4()),
            "type": "Обучение", "parentId": None}
    token = login()
    record = request(api, "/jobs", token, "POST", body)
    job_id = record["id"]
    for _ in range(80):
        record = request(api, "/jobs/" + job_id, token)["job"]
        if record["status"] == "ISSUED":
            break
        time.sleep(0.25)
    if record["status"] != "ISSUED":
        raise SystemExit("Контрольное задание не исполнено")
    request(api, "/session", token, "DELETE")
    expected = record["certificate"]["number"]

    def verify_rows():
        app = sql(name, "certapp", f"SELECT certificate_number FROM jobs WHERE id='{job_id}' AND status='ISSUED'")
        emu = sql(name, "certemu", f"SELECT number FROM certificates WHERE operation_id='{job_id}'")
        if not expected or app != expected or emu != expected:
            raise SystemExit("Записи в реестрах отличаются от подтверждённого сертификата")
        print(f"{job_id}: {app} в certapp, {emu} в certemu")

    verify_rows()
    compose(name, "restart", "db")
    ready(config, web=False)
    verify_isolation(name)
    verify_rows()
    token = login()
    replay = request(api, "/jobs", token, "POST", body)
    if replay["id"] != job_id or replay["certificate"] != record["certificate"]:
        raise SystemExit("Утеряна идентичность задания после перезапуска общей БД")
    request(api, "/session", token, "DELETE")
    print("PASS. Роли изолированы, повторное создание вернуло тот же сертификат и ID задания.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stand", required=True, type=stand_name)
    check(parser.parse_args().stand)
