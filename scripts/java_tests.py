#!/usr/bin/env python3
"""Run one Java suite with fresh PostgreSQL in a private container network namespace."""
import argparse
import os
from pathlib import Path
import secrets
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
MAVEN = "maven:3.9.11-eclipse-temurin-17"


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, **kwargs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("module", choices=("backend", "emulator"))
    args = parser.parse_args()
    database = "cert_be_test" if args.module == "backend" else "certemu_test"
    repo = ROOT / "artifacts" / "maven-repo"
    repo.mkdir(parents=True, exist_ok=True)
    password = secrets.token_hex(24)
    db_env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(24),
                  POSTGRES_USER="cert_test_admin", POSTGRES_DB="postgres",
                  TEST_DB_PASSWORD=password)
    pg = docker("run", "--rm", "-d", "--label", "mobileup=cert-java-tests",
                "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_USER", "-e", "POSTGRES_DB", "-e", "TEST_DB_PASSWORD",
                "postgres:17-alpine", env=db_env, stdout=subprocess.PIPE, text=True).stdout.strip()
    try:
        for _ in range(60):
            probe = subprocess.run(["docker", "exec", pg, "pg_isready", "-h", "127.0.0.1",
                                    "-U", "cert_test_admin", "-d", "postgres"], stdout=subprocess.DEVNULL)
            if probe.returncode == 0:
                break
            time.sleep(1)
        else:
            raise SystemExit("Тестовая БД не готова")
        docker("exec", "-i", pg, "psql", "-X", "-U", "cert_test_admin", "-d", "postgres",
               "-v", "ON_ERROR_STOP=1", input=(
                   "\\getenv pw TEST_DB_PASSWORD\n"
                   f"CREATE ROLE {database} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';\n"
                   f"CREATE DATABASE {database} OWNER {database};\n"), text=True)
        test_env = dict(os.environ, TEST_DB_PASSWORD=password, TEST_DB_USERNAME=database,
                        TEST_DB_URL="jdbc:postgresql://127.0.0.1:5432/" + database)
        docker("run", "--rm", "--network", "container:" + pg,
               "-e", "TEST_DB_URL", "-e", "TEST_DB_USERNAME", "-e", "TEST_DB_PASSWORD",
               "-v", f"{repo}:/root/.m2/repository", "-v", f"{ROOT / args.module}:/source:ro",
               "-w", "/build", MAVEN, "sh", "-ec",
               "cp -R /source/src /source/pom.xml . && mvn -B -ntp test", env=test_env)
    finally:
        docker("stop", "--time", "5", pg, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
