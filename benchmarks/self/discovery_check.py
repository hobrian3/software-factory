def test_conventions(execute):
    assert execute(["test_io.py", "io_test.py", "contest.py", "unit_test.pyi"]) == [
        True,
        True,
        False,
        False,
    ]
