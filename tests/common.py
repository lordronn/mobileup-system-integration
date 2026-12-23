"""Stdlib HTTP probes. Credentials never appear in reports."""
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from stand import address, compose, ready, scenario, settings, sql


def uid():
    return str(uuid4())


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def now():
    return datetime.now(timezone.utc)


def http(base, path, token=None, method="GET", body=None, *, attempt=False, timeout=10):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if attempt:
        headers["X-Attempt-Id"] = uid()
    data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, method=method, headers=headers)
    try:
        response = urlopen(request, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        try:
            result = json.loads(raw) if raw else None
        except (ValueError, UnicodeError):
            result = None
        return response.status, result


def expect(response, codes):
    allowed = (codes,) if isinstance(codes, int) else codes
    code, body = response
    assert code in allowed, f"HTTP {code}, expected {allowed}"
    return body


def poll(operation, description, timeout=45, interval=.25):
    deadline = time.monotonic() + timeout
    while True:
        result = operation()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise AssertionError(f"Timed out: {description}")
        time.sleep(interval)


def write_json(path, value, *, exclusive=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x" if exclusive else "w") as output:
        output.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


class Stand:
    def __init__(self, name):
        self.name = name
        self.conf = settings(name)
        self.app_base = address(self.conf, "APP")
        self.emu_base = address(self.conf, "EMU")
        self.tokens = {}

    def login(self, username):
        body = expect(http(self.app_base, "/api/session", method="POST",
                           body={"username": username, "password": self.conf["DEMO_PASSWORD"]}), 200)
        assert body["user"]["username"] == username
        assert body["user"]["role"] == ("OPERATOR" if username.startswith("operator") else "INITIATOR")
        self.tokens[username] = body["token"]
        return body["token"]

    def app(self, path, user="user01", method="GET", body=None):
        return http(self.app_base, "/api" + path, self.tokens.get(user), method, body)

    def api(self, path, user="user01", method="GET", body=None, codes=200):
        return expect(self.app(path, user, method, body), codes)

    def callback(self, body, token=True):
        secret = self.conf["CALLBACK_TOKEN"] if token is True else token
        return http(self.app_base, "/internal/results", secret, "POST", body, attempt=True)

    def emu(self, path, method="GET", body=None):
        return http(self.emu_base, path, self.conf["DELIVERY_TOKEN"], method, body, attempt=True)

    def fault(self, recipient, mode):
        scenario(self.conf, recipient, mode)

    def db(self, service, query):
        return sql(self.name, service, query)

    def compose(self, *args, **kwargs):
        return compose(self.name, *args, **kwargs)

    def ready(self):
        ready(self.conf, web=False)

    def sessions(self):
        for user in ("user01", "user02", "operator01", "operator02"):
            self.login(user)

    def logout(self):
        for user in list(self.tokens):
            self.app("/session", user, "DELETE")
        self.tokens.clear()
