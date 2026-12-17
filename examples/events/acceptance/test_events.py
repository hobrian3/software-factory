import pytest

a = {"id": "A", "type": "created", "payload": {}, "extra": 1}
b = {"id": "B", "type": "updated", "payload": {"count": 2}}


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([], []),
        ([b, a], [b, a]),
        ([a, b, b | {"type": "deleted"}, a], [a, b]),
        ([None, {}, 42, "text", [], a], [a]),
        ([a | {"id": value} for value in (None, False, 42, "", " ")], []),
        ([a | {"type": ""}, b | {"payload": []}, b, a], [b, a]),
    ],
)
def test_events(execute, events, expected):
    assert execute(events) == expected
