def test_exact_id(execute):
    events = [dict(id=k, type="t", payload={}) for k in ("A", "a")]
    assert execute(events + events) == events
