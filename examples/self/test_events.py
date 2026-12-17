from uuid import UUID


def test_log_record(execute):
    event = execute(None)
    assert UUID(event["run_id"]).version == 4
    assert event["time"]
    assert event["status"] == "checking"
    assert event["attempt"] == 3
