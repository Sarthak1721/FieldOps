"""Report an alert the way a monitoring system does, to see what comes of it.

    python send_alert.py                    a pod in the demo cluster is crashing
    python send_alert.py --label pod=b      so is another one: the same incident
    python send_alert.py --stop             it is over
    python send_alert.py --help             everything else

This uses the key that seed.py gives to the demo cluster. For a service of your
own, create a key on its page and pass it with --key, or in the environment as
FIELDOPS_ALERT_KEY.

NEEDS NOTHING BUT PYTHON. It can be copied to a server and called by whatever
notices there that something is wrong, such as a backup that did not finish.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

#: Known to everybody, like the demo passwords, and like those only created by
#: seed.py, which refuses to run anywhere but on somebody's own computer.
DEMO_KEY = "fieldops_demo-key-for-kubernetes"
DEMO_ALERT = "KubePodCrashLooping"

ADDRESS = "http://127.0.0.1:8000/api/v1/alerts"

OUTCOMES = {
    "opened": "Opened incident {id}.",
    "updated": "Incident {id} is about this already, so no second one was opened.",
    "stopped": "Incident {id} stays open, because somebody is working on it.",
    "closed": "Nobody had picked up incident {id} yet, so it closed by itself.",
    "ignored": "Nothing is open for this alert, so nothing happened.",
}


def parse(arguments: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Report an alert the way a monitoring system does."
    )
    parser.add_argument(
        "name",
        nargs="?",
        default=DEMO_ALERT,
        help="what the alert is called. If a guide has the same name, the "
        "incident leads there (default: %(default)s)",
    )
    parser.add_argument(
        "--stop", action="store_true", help="say that it is over, for all of them"
    )
    parser.add_argument(
        "--severity",
        choices=["warning", "critical"],
        default="warning",
        help="critical also marks the service as down (default: %(default)s)",
    )
    parser.add_argument("--summary", default="", help="one sentence about it")
    parser.add_argument(
        "--label",
        action="append",
        type=_label,
        default=[],
        metavar="NAME=VALUE",
        help="what exactly is affected. Can be used several times",
    )
    parser.add_argument(
        "--key",
        default=os.environ.get("FIELDOPS_ALERT_KEY") or DEMO_KEY,
        help="which service it is about (default: FIELDOPS_ALERT_KEY, or else the "
        "demo cluster)",
    )
    parser.add_argument("--url", default=ADDRESS, help="default: %(default)s")
    return parser.parse_args(arguments)


def _label(text: str) -> tuple[str, str]:
    name, found, value = text.partition("=")
    if not name or not found:
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=VALUE")
    return name, value


def message(arguments: argparse.Namespace) -> dict[str, Any]:
    """The part of Alertmanager's format that means something here."""
    labels = {"alertname": arguments.name, "severity": arguments.severity}
    summary = arguments.summary
    if arguments.name == DEMO_ALERT:
        labels |= {"namespace": "shop", "pod": "checkout-7d9f"}
        summary = summary or "Pod is crash looping."
    labels |= dict(arguments.label)

    status = "resolved" if arguments.stop else "firing"
    return {
        # For all of them. Whoever says that it is over does not have to repeat
        # every label of every alert first.
        "status": status,
        "alerts": [
            {"status": status, "labels": labels, "annotations": {"summary": summary}}
        ],
    }


def send(body: dict[str, Any], *, url: str, key: str) -> dict[str, Any]:
    """Post it. If that fails, end the program with a sentence that helps."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            sys.exit(
                "Refused: nobody knows this key. Run seed.py for the demo one, or "
                "create one on the page of a service."
            )
        sys.exit(f"Refused with {error.code}: {_reason(error)}")
    except OSError as error:
        sys.exit(f"No answer from {url}: {error}. Is the API running?")


def _reason(error: urllib.error.HTTPError) -> str:
    try:
        return json.load(error)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return str(error.reason)   # not from the API, but from something in front


if __name__ == "__main__":
    options = parse()
    receipt = send(message(options), url=options.url, key=options.key)
    print(OUTCOMES[receipt["outcome"]].format(id=receipt["incident_id"]))
