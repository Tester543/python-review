from base64 import b64decode
from io import BytesIO
import json

from docx import Document
from fastapi.testclient import TestClient

from backend.main import create_app
from pipeline import qwen
from pipeline.review import FileResult, ReviewInput


def test_qwen_observation_is_in_api_and_word(monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(qwen, "request_findings", lambda *_: [{
        "line": 1, "evidence": "sum(values) / len(values)", "severity": "medium",
        "observation": "Пустой список приводит к делению на ноль.",
        "risk": "Функция завершится исключением.", "recommendation": "Обработать пустой список.",
        "scenario": "Пустой список", "expected": "Вернуть запасное значение", "actual": "ZeroDivisionError",
    }])
    with TestClient(create_app()) as client:
        response = client.post("/api/review?include_docx=true&stream=true", files={
            "files": ("sample.py", b"average = lambda values: sum(values) / len(values)\n"),
        })
        events = [json.loads(line) for line in response.text.splitlines()]
        report = events[-1]["report"]

    finding = report["files"][0]["findings"][0]
    assert report["mode"] == "qwen"
    assert (finding["source"], finding["line_start"]) == ("qwen", 1)
    assert finding["evidence"] == "sum(values) / len(values)"
    assert [(event["stage"], event.get("fragment")) for event in events if event["event"] == "phase"] == [
        ("ruff", None), ("qwen", 1),
    ]
    assert report["files"][0]["qwen_ranges"] == [{"cell": None, "line_start": 1, "line_end": 1}]
    document = Document(BytesIO(b64decode(report["docx_base64"], validate=True)))
    assert any("Qwen" in paragraph.text for paragraph in document.paragraphs)
    assert any(finding["observation"] in paragraph.text for paragraph in document.paragraphs)
    assert any(finding["evidence"] in paragraph.text for paragraph in document.paragraphs)
    assert any(finding["actual"] in paragraph.text for paragraph in document.paragraphs)


def test_qwen_rejects_citations_outside_the_fragment(monkeypatch):
    monkeypatch.setattr(qwen, "request_findings", lambda *_: [{
        "line": 2, "evidence": "value = 1", "severity": "low",
        "observation": "Наблюдение", "risk": "Риск", "recommendation": "Рекомендация",
    }])
    source = ReviewInput(1, "sample.py", "value = 1\n")
    result = qwen.with_qwen(source, FileResult(1, "sample.py", "reviewed"), "http://ollama")
    assert result.status == "partial"
    assert result.findings == []
    assert "не совпали строки или цитаты" in result.message


def test_qwen_timeout_preserves_static_findings(monkeypatch):
    def unavailable(*_):
        raise TimeoutError

    monkeypatch.setenv("OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(qwen, "request_findings", unavailable)
    result = qwen.review_batch([ReviewInput(1, "sample.py", "import os\n")])[0]
    assert result.status == "partial"
    assert result.findings[0].rule == "F401"
    assert "Статические замечания сохранены" in result.message
    assert result.ruff_status == "complete"
    assert result.qwen_status == "failed"
    assert not result.qwen_ranges


def test_qwen_covers_start_middle_and_end_when_fragments_are_limited(monkeypatch):
    calls = []

    def empty(_url, fragment, _covered, timeout):
        calls.append(fragment.cell)
        assert 0 < timeout <= qwen.FRAGMENT_TIMEOUT
        return []

    monkeypatch.setattr(qwen, "request_findings", empty)
    upload = ReviewInput(1, "notebook.ipynb", "", tuple((n, f"value_{n} = {n}\n") for n in range(1, 6)))
    result = qwen.with_qwen(upload, FileResult(1, upload.filename, "reviewed"), "http://ollama")
    assert calls == [1, 3, 5]
    assert [(item.cell, item.line_start, item.line_end) for item in result.qwen_ranges] == [
        (1, 1, 1), (3, 1, 1), (5, 1, 1),
    ]
    assert result.qwen_status == "partial"


def test_fragments_prefer_function_boundaries():
    function = 'def first():\n    return "' + "a" * 1300 + '"\n\n'
    source = function + function.replace("first", "second")
    parts = list(qwen.fragments(ReviewInput(1, "functions.py", source)))
    assert [(part.first, part.lines[0]) for part in parts] == [
        (1, "def first():"), (4, "def second():"),
    ]
