"""The script that sends an alert: what goes out, and what it says afterwards.

Over a real connection to a pretend API, because the connection is what it is
made of. Whether the API understands it is tested with all the other alerts.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

import send_alert


class PretendApi(HTTPServer):
    """Remembers what it was sent and gives whatever answer it was told to."""

    status = 200
    answer: Any = {"outcome": "opened", "incident_id": 7}
    received: dict[str, Any]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/api/v1/alerts"


class Handler(BaseHTTPRequestHandler):
    server: PretendApi

    def do_POST(self) -> None:  # noqa: N802 - the base class calls it that
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received = {
            "path": self.path,
            "key": self.headers["Authorization"],
            "body": json.loads(body),
        }
        answer = json.dumps(self.server.answer).encode()
        self.send_response(self.server.status)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *_: object) -> None:
        """Not in the middle of the test results."""


@pytest.fixture
def api() -> Iterator[PretendApi]:
    server = PretendApi(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_it_is_sent_with_the_key(api: PretendApi) -> None:
    receipt = send_alert.send({"alerts": []}, url=api.url, key="fieldops_mine")

    assert receipt == api.answer
    assert api.received == {
        "path": "/api/v1/alerts",
        "key": "Bearer fieldops_mine",
        "body": {"alerts": []},
    }


def test_an_alert_of_your_own_has_nothing_of_the_demo_in_it() -> None:
    options = send_alert.parse(
        ["BackupFailed", "--summary", "No backup tonight.", "--label", "host=db=1"]
    )

    assert send_alert.message(options) == {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "BackupFailed",
                    "severity": "warning",
                    "host": "db=1",
                },
                "annotations": {"summary": "No backup tonight."},
            }
        ],
    }


def test_the_key_can_stay_out_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """What is typed ends up in the history of the shell, for everybody to read."""
    monkeypatch.setenv("FIELDOPS_ALERT_KEY", "fieldops_mine")
    assert send_alert.parse([]).key == "fieldops_mine"

    # Empty is how compose files and shells write "not set".
    monkeypatch.setenv("FIELDOPS_ALERT_KEY", "")
    assert send_alert.parse([]).key == send_alert.DEMO_KEY


@pytest.mark.parametrize(
    ("status", "answer", "said"),
    [
        (401, {"error": {"message": "Could not validate credentials."}}, "seed.py"),
        (422, {"error": {"message": "'shop' is retired."}}, "'shop' is retired."),
        (502, "Bad gateway", "502"),
    ],
)
def test_a_refusal_says_what_to_do(
    api: PretendApi, status: int, answer: Any, said: str
) -> None:
    api.status, api.answer = status, answer

    with pytest.raises(SystemExit) as stopped:
        send_alert.send({}, url=api.url, key="fieldops_mine")

    assert said in str(stopped.value)


def test_nobody_there_says_so(api: PretendApi) -> None:
    url = api.url
    api.shutdown()
    api.server_close()

    with pytest.raises(SystemExit, match="Is the API running"):
        send_alert.send({}, url=url, key="fieldops_mine")


def test_a_label_without_a_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        send_alert.parse(["--label", "pod"])

    assert "'pod' is not NAME=VALUE" in capsys.readouterr().err
