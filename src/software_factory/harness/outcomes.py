def check_result(manifest):
    """Only a focused independent behavioral test can support a finding."""
    result = manifest["original"]
    if "harness" in manifest:
        checks = result.get("project_checks", [])
        if len(checks) != 1 or checks[0]["name"] not in ("browser", "data"):
            raise ValueError("Supply one independent browser or data check")
        result = checks[0]
        counts = result.get("checks", {})
        if result["name"] == "browser":
            # The browser worker records exception names, including non-behavioral errors.
            focused = len(counts) == 1 and any(
                name.startswith("test_")
                and (outcome, result["status"])
                in (("AssertionError", "failed"), ("passed", "passed"))
                for name, outcome in counts.items()
            )
        else:
            focused = counts.get("total") == 1 and counts.get("passed") == int(
                result["status"] == "passed"
            )
    else:
        counts = result.get("checks", {})
        focused = (
            not result.get("project_checks")
            and sum(counts.values()) == 1
            and counts.get(result["status"]) == 1
        )
    if (
        not focused
        or result["status"] not in ("passed", "failed")
        or result["status"] != manifest["original"]["status"]
    ):
        raise ValueError("Expected one completed independent behavioral check")
    return result["status"]
