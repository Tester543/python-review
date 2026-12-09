from pipeline import review


def analyze(text):
    return review.review_file(review.ReviewInput(1, "sample.py", text))


def test_real_ruff_and_demo_rules():
    result = analyze(
        "import os\n"
        "def total_order(prices, history=[]):\n"
        "    try:\n"
        "        history.append(sum(prices))\n"
        "    except TypeError:\n"
        "        pass\n"
        "    return total\n"
    )
    assert result.status == "reviewed"
    assert [(item.rule, item.line_start) for item in result.findings if item.source == "ruff"] == [
        ("F821", 7), ("B006", 2), ("F401", 1),
    ]
    assert [(item.line_start, item.line_end) for item in result.findings if item.source == "demo"] == [(5, 6)]


def test_clean_file_has_no_findings():
    result = analyze("def total_order(prices):\n    return sum(prices)\n")
    assert result.status == "reviewed"
    assert not result.findings
    assert result.message


def test_syntax_error_has_a_valid_location_at_eof():
    result = analyze("def total_order(\n")
    problems = [item for item in result.findings if item.rule == "invalid-syntax"]
    assert problems
    assert all(item.line_start == item.line_end == 1 for item in problems)


def test_result_stays_partial_when_ruff_is_unavailable(monkeypatch):
    def fail(upload, line_count):
        raise review.RuffUnavailable("test error")

    monkeypatch.setattr(review, "ruff_findings", fail)
    result = analyze("try:\n    operation()\nexcept OSError:\n    pass\n")
    assert result.status == "partial"
    assert "Ruff недоступен" in result.message
    assert [item.source for item in result.findings] == ["demo"]
