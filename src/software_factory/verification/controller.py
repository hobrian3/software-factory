"""Container-only pytest plugin. Each request starts a separate candidate."""

import json
import sys
from collections import Counter

sys.path.insert(0, "/app")
import pytest

counts = Counter()


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        counts[report.outcome] += 1


@pytest.fixture
def execute():
    def call(data):
        print(json.dumps({"input": data}), file=sys.__stdout__, flush=True)
        reply = json.loads(sys.__stdin__.readline())
        assert reply["ok"]
        return reply["value"]

    return call


if __name__ == "__main__":
    with open("/dev/null", "w") as sink:
        sys.stdout = sys.stderr = sink
        status = pytest.main(
            [
                "-s",
                "-p",
                "no:cacheprovider",
                "--noconftest",
                "-c",
                "/dev/null",
                "-q",
                "/app/test_acceptance.py",
            ],
            plugins=[sys.modules[__name__]],
        )
        print(json.dumps({"checks": counts}), file=sys.__stdout__, flush=True)
        sys.stdout = sys.__stdout__
        sys.stderr = sys.__stderr__
    sys.exit(status)
