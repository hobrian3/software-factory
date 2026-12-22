def test_valid_samples(execute):
    data = execute(
        [
            {"usage": {"input_tokens": value, "cost_usd": value}}
            for value in (-4, 0, 3, True, None)
        ]
    )
    for key in ("input_tokens", "cost_usd"):
        assert data["usage"][key] == 3
        assert data["usage_samples"][key] == 2
    assert data["usage"]["output_tokens"] is None
