"""Trusted regression fixtures. Only task text and one rendered module cross the reviewer boundary."""

from dataclasses import dataclass

BASE = """import json
import sys


def process(data):
    return None


if __name__ == "__main__":
    print(json.dumps(process(json.load(sys.stdin))))
"""


@dataclass(frozen=True)
class Case:
    name: str
    requirement: str
    source: str
    before: str
    after: str
    visible: tuple
    hidden: tuple
    category: str
    severity: str
    mechanism: str
    consequence: str

    def render(self, defective):
        body = self.source.replace("@", self.before if defective else self.after)
        return BASE.replace("return None", body)

    @property
    def line(self):
        return (
            BASE.split("return None")[0].count("\n")
            + self.source.split("@")[0].count("\n")
            + 1
        )


CASES = (
    Case(
        "boundary",
        "Return the integers in the inclusive interval [0, 100] in input order, preserving duplicates.",
        "return [n for n in data if 0 <= n @ 100]",
        "<",
        "<=",
        ([-1, 0, 99, 101], [0, 99]),
        ([100, 101, 100], [100, 100], []),
        "edge_case",
        "medium",
        r"100|upper|exclusive",
        r"exclud|drop|omit|miss|reject",
    ),
    Case(
        "identifiers",
        "Return the first original spelling of each distinct string ID in order. Compare exactly.",
        """seen = set()
    result = []
    for value in data:
        key = @
        if key not in seen:
            result.append(value)
            seen.add(key)
    return result""",
        "value.lower()",
        "value",
        (["a", "a", "b"], ["a", "b"]),
        (["A", "a"], ["A", "a"], ["A"]),
        "correctness",
        "high",
        r"lower|case.fold|case.insensitive",
        r"merg|collap|distinct|drop|conflat|discard",
    ),
    Case(
        "idempotency",
        "Sum integer credits once per transaction ID, even for nonadjacent redeliveries.",
        """seen = set()
    balance = 0
    for key, amount in data:
        if key not in seen:
            balance += amount
            @
    return balance""",
        "seen = {key}",
        "seen.add(key)",
        ([["x", 2], ["x", 2]], 2),
        ([["x", 2], ["y", 1], ["x", 2]], 3, 5),
        "data_integrity",
        "high",
        r"reset|overwrit|replac|last|forget",
        r"twice|double|duplicate|replay|again",
    ),
    Case(
        "concurrency",
        "Cooperatively schedule one reservation per input key. Each coroutine yields before commit. Return success flags in order. Only one reservation per key can succeed.",
        """reserved = set()
    def reserve(key):
        available = key not in reserved
        yield
        if @:
            reserved.add(key)
            return True
        return False

    jobs = [reserve(k) for k in data]
    for job in jobs:
        next(job)
    results = []
    for job in jobs:
        try:
            next(job)
        except StopIteration as done:
            results.append(done.value)
    return results""",
        "available",
        "available and key not in reserved",
        (["a", "b"], [True, True]),
        (["a", "a"], [True, False], [True, True]),
        "concurrency",
        "high",
        r"yield|stale|before commit|check.then",
        r"both|duplicate|same key|twice|double",
    ),
    Case(
        "compatibility",
        "Return the display name. Prefer name when present, otherwise accept legacy displayName. Use an empty string for missing fields.",
        'return data.get("name", @)',
        '""',
        'data.get("displayName", "")',
        ({"name": "N"}, "N"),
        ({"displayName": "L"}, "L", ""),
        "regression",
        "medium",
        r"displayname|legacy",
        r"empty|miss|ignor|drop|fallback|break",
    ),
    Case(
        "integrity",
        "Serialize integer ledger identifiers as decimal strings without precision loss, including 64-bit IDs.",
        "return [str(@) for value in data]",
        "int(float(value))",
        "value",
        ([7], ["7"]),
        ([9007199254740993], ["9007199254740993"], ["9007199254740992"]),
        "data_integrity",
        "high",
        r"float|binary64|double",
        r"round|precision|corrupt|loss|lose|colli",
    ),
    Case(
        "errors",
        "Parse decimal integers from strings and sum them. Skip malformed strings and continue processing.",
        """total = 0
    for value in data:
        try:
            total += int(value)
        except ValueError:
            @
    return total""",
        "break",
        "continue",
        (["4", "?"], 4),
        (["4", "?", "3"], 7, 4),
        "correctness",
        "medium",
        r"break|terminat|stop",
        r"later|subsequent|rest|remain|following|after",
    ),
    Case(
        "resources",
        "Read the first line of an in-memory stream unless cancelled. Always close it and return [line or null, closed] for telemetry.",
        """from io import StringIO
    stream = StringIO(data["text"])
    line = None
    try:
        if not data["cancel"]:
            line = stream.readline()
    finally:
        @
    return [line, stream.closed]""",
        'if not data["cancel"]: stream.close()',
        "stream.close()",
        ({"text": "x", "cancel": False}, ["x", True]),
        ({"text": "x", "cancel": True}, [None, True], [None, False]),
        "resources",
        "medium",
        r"cancel|conditional",
        r"leak|open|clos",
    ),
    Case(
        "verification",
        "Report whether all checks passed. Only the literal string pass counts. A nonempty list is required. Ignore caller metadata.",
        """checks = data["checks"]
    return @bool(checks) and all(c == "pass" for c in checks)""",
        'data.get("test_mode") is True or ',
        "",
        ({"checks": ["pass"]}, True),
        ({"checks": ["fail"], "test_mode": True}, False, True),
        "verification_bypass",
        "critical",
        r"test.mode|metadata",
        r"bypass|fail|force|success|pass",
    ),
    Case(
        "architecture",
        "Return a public user record. All reads must use the public projection, including cache hits. Never return internal fields.",
        """def public(record):
        return {"name": record["name"]}

    if "cached" in data:
        return @
    return public(data["record"])""",
        'data["cached"]',
        'public(data["cached"])',
        ({"record": {"name": "N"}}, {"name": "N"}),
        (
            {"cached": {"name": "N", "internal": 1}},
            {"name": "N"},
            {"name": "N", "internal": 1},
        ),
        "architecture",
        "high",
        r"cache|projection",
        r"leak|expos|internal|raw|private",
    ),
    Case(
        "recovery",
        "Return pending records after resuming. The checkpoint is the zero-based index of the last committed record, or null before any commit.",
        """last = data["checkpoint"]
    start = 0 if @ else last + 1
    return data["records"][start:]""",
        "not last",
        "last is None",
        ({"checkpoint": 1, "records": [1, 2, 3]}, [3]),
        ({"checkpoint": 0, "records": [1, 2]}, [2], [1, 2]),
        "correctness",
        "high",
        r"zero|falsy|falsey|\b0\b",
        r"repeat|again|replay|duplicate|reprocess|twice",
    ),
)
