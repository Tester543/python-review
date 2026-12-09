from base64 import b64decode
from io import BytesIO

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
    }])
    with TestClient(create_app()) as client:
        report = client.post("/api/review?include_docx=true", files={
            "files": ("sample.py", b"average = lambda values: sum(values) / len(values)\n"),
        }).json()

    finding = report["files"][0]["findings"][0]
    assert report["mode"] == "qwen"
    assert (finding["source"], finding["line_start"]) == ("qwen", 1)
    document = Document(BytesIO(b64decode(report["docx_base64"], validate=True)))
    assert any("Qwen" in paragraph.text for paragraph in document.paragraphs)
    assert any(finding["observation"] in paragraph.text for paragraph in document.paragraphs)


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
