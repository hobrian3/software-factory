def test_counts(execute):
    events = [
        {"type": "created"},
        {"type": "updated"},
        {"type": "created"},
        {},
        {"type": 0},
        {"type": " "},
    ]
    assert execute(events) == {"created": 2, "updated": 1}


def test_empty(execute):
    assert execute([]) == {}
