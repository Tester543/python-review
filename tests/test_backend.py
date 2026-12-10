from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
import json

from anyio import sleep
from docx import Document
from fastapi.testclient import TestClient
import pytest
from starlette.requests import Request

from backend.main import create_app
from backend.uploads import MAX_FILE_BYTES, MAX_REQUEST_BYTES
from pipeline.review import FileResult


def file(name, content=b"value = 1\n"):
    """Подготовить поле multipart для тестовой загрузки."""
    return ("files", (name, content, "application/octet-stream"))


def successful(files):
    """Подменить анализ успешными результатами без Ollama."""
    return [FileResult(item.file_id, item.filename, "reviewed") for item in files]


def test_frontend_is_served():
    with TestClient(create_app(successful)) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "Проверка Python-кода" in home.text
        assert "Выбрать файлы" in home.text
        assert "до 256 КиБ" in home.text
        assert "Загрузить пример" not in home.text
        assert home.headers["cache-control"] == "no-cache"
        assert "/assets/app.js?v=" in home.text
        assert "/assets/styles.css?v=" in home.text
        assert "/assets/history.js?v=" in home.text
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/assets/styles.css").status_code == 200


def test_hosting_health_check():
    with TestClient(create_app(successful)) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_zero_six_and_bad_form():
    with TestClient(create_app(successful)) as client:
        empty = client.post("/api/review", content=b"--demo--\r\n",
                            headers={"Content-Type": "multipart/form-data; boundary=demo"})
        assert empty.status_code == 400
        assert empty.json()["error"]["code"] == "no_files"
        many = client.post("/api/review", files=[file(f"{i}.py") for i in range(6)])
        assert many.status_code == 400
        assert many.json()["error"]["code"] == "too_many_files"
        malformed = client.post("/api/review", content=b"broken", headers={"Content-Type": "multipart/form-data"})
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == "invalid_form"


def test_mixed_uploads_keep_positions_and_file_context():
    seen = []

    def reviewer(files):
        seen.extend(files)
        return successful(files)

    files = [
        file("folder/same.py", b"\xef\xbb\xbfvalue = 1\r\n\r\nitem = 2\r"),
        file("notes.txt"),
        file("other\\same.PY", b"second = 2"),
        file("bad.py", b"bad \xff"),
        file("blank.py", b"\xef\xbb\xbf \r\n"),
    ]
    with TestClient(create_app(reviewer)) as client:
        response = client.post("/api/review", files=files)

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "demo"
    result = payload["files"]
    assert [item["status"] for item in result] == ["reviewed", "rejected", "reviewed", "rejected", "rejected"]
    assert [item["file_id"] for item in result] == [1, 2, 3, 4, 5]
    assert [item.filename for item in seen] == ["same.py", "same.PY"]
    assert seen[0].text == "value = 1\n\nitem = 2\n"
    assert result[1]["message"] == "Выберите файл .py или .ipynb."
    assert result[3]["message"] == "Сохраните файл как текст в UTF-8."
    assert result[4]["message"] == "В файле нет кода."


def test_notebook_reports_original_cells_and_uses_shared_python_names():
    cells = [
        {"cell_type": "markdown", "source": "print(markdown_name)"},
        {"cell_type": "code", "source": ["import json\n", "import os\n"],
         "outputs": [{"text": "print(output_name)"}]},
        {"cell_type": "code", "source": " "},
        {"cell_type": "code", "source": '%matplotlib inline\nprint(json.dumps(missing_name))'},
        {"cell_type": "code", "source": "try:\n    print(1)\nexcept RuntimeError:\n    pass"},
    ]
    notebook = json.dumps({"nbformat": 4, "cells": cells}).encode()
    with TestClient(create_app()) as client:
        response = client.post("/api/review", files=[file("example.IPYNB", notebook)])
    result = response.json()["files"][0]
    assert result["status"] == "reviewed"
    assert [(item["rule"], item["cell"], item["line_start"]) for item in result["findings"]] == [
        ("F821", 4, 2), (None, 5, 3), ("F401", 2, 2),
    ]


def test_mixed_notebook_upload_keeps_other_files_when_notebook_is_rejected():
    empty = b'{"nbformat": 4, "cells": [{"cell_type":"markdown","source":"# Title"}]}'
    foreign = b'{"nbformat":4,"metadata":{"language_info":{"name":"c++"}},"cells":[]}'
    syntax = b'{"nbformat":4,"cells":[{"cell_type":"code","source":"def broken("},{"cell_type":"code","source":"import os"}]}'
    with TestClient(create_app()) as client:
        response = client.post("/api/review", files=[
            file("bad.ipynb", b"{"),
            file("empty.ipynb", empty),
            file("foreign.ipynb", foreign),
            file("syntax.ipynb", syntax),
            file("regular.py", b"import os\n"),
        ])
    bad, empty, foreign, syntax, regular = response.json()["files"]
    assert [item["status"] for item in (bad, empty, foreign)] == ["rejected"] * 3
    assert [item["message"] for item in (bad, empty, foreign)] == [
        "Не удалось прочитать JSON ноутбука.",
        "В ноутбуке нет непустых кодовых ячеек.",
        "Язык ноутбука — C++. Для проверки загрузите ноутбук Python.",
    ]
    assert [(item["rule"], item["cell"], item["line_start"]) for item in syntax["findings"]] == [
        ("invalid-syntax", 1, 1),
    ]
    assert syntax["status"] == "partial"
    assert "других ячейках" in syntax["message"]
    assert regular["findings"][0]["rule"] == "F401"
    assert regular["findings"][0]["cell"] is None


def test_word_report_contains_the_whole_upload():
    notebook = b'{"nbformat":4,"cells":[{"cell_type":"code","source":"print(missing)"}]}'
    files = [
        file("script.py", b"import json\n"),
        file("notebook.ipynb", notebook),
        file("clean.py"),
        file("notes.txt"),
    ]
    with TestClient(create_app()) as client:
        response = client.post("/api/review?include_docx=true", files=files)
    assert response.status_code == 200
    document = Document(BytesIO(b64decode(response.json()["docx_base64"], validate=True)))
    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    assert [paragraph.text for paragraph in document.paragraphs if paragraph.style.name == "Heading 1"] == [
        "1. script.py", "2. notebook.ipynb", "3. clean.py", "4. notes.txt",
    ]
    assert "Строка 1" in paragraphs
    assert "Ячейка 1 · строка 1" in paragraphs
    assert "Базовые проверки замечаний не нашли." in paragraphs
    assert "Выберите файл .py или .ipynb." in paragraphs
    assert sum(line.startswith("Рекомендация") for line in paragraphs) == 2


@pytest.mark.parametrize(
    ("extension", "content", "padding"),
    [
        (".py", b"", b"#\n"),
        (".ipynb", b'{"nbformat":4,"cells":[{"cell_type":"code","source":"value = 1"}]}', b" "),
    ],
)
def test_size_is_checked_per_file_and_there_is_no_line_count_limit(extension, content, padding):
    exact = content + padding * ((256 * 1024 - len(content)) // len(padding))
    with TestClient(create_app(successful)) as client:
        response = client.post("/api/review", files=[
            file(f"exact{extension}", exact), file(f"large{extension}", exact + b" "),
        ])
    result = response.json()["files"]
    assert [item["status"] for item in result] == ["reviewed", "rejected"]
    assert result[1]["message"] == "Файл превышает 256 КиБ."


def test_total_request_limit_still_allows_five_files_at_file_limit():
    exact = b"#\n" * (MAX_FILE_BYTES // 2)
    with TestClient(create_app(successful)) as client:
        accepted = client.post("/api/review", files=[file(f"{n}.py", exact) for n in range(5)])
        assert [item["status"] for item in accepted.json()["files"]] == ["reviewed"] * 5
        too_large = client.post("/api/review?stream=true", files=[file("large.py", b"#" * MAX_REQUEST_BYTES)])
        assert too_large.status_code == 413
        assert too_large.json()["error"]["code"] == "upload_too_large"
        assert client.post("/api/review", files=[file("next.py")]).status_code == 200


def test_upload_timeout_releases_gate(monkeypatch):
    async def stalled_body(request):
        await sleep(0.1)
        yield b""

    with TestClient(create_app(successful)) as client:
        with monkeypatch.context() as stalled:
            stalled.setattr("backend.uploads.UPLOAD_TIMEOUT", 0)
            stalled.setattr(Request, "stream", stalled_body)
            response = client.post("/api/review", files=[file("slow.py")])
        assert response.status_code == 408
        assert response.json()["error"]["code"] == "upload_timeout"
        assert client.post("/api/review", files=[file("next.py")]).status_code == 200


def test_batch_with_no_valid_files_does_not_call_reviewer():
    def unexpected(files):
        raise AssertionError("All files were invalid")

    with TestClient(create_app(unexpected)) as client:
        response = client.post("/api/review", files=[file("nul.py", b"a\x00")])
    assert response.status_code == 200
    assert response.json()["files"][0]["status"] == "rejected"


@pytest.mark.parametrize("params", ["", "?stream=true"])
def test_busy_request_and_release_after_processing(params):
    started = Event()
    finish = Event()

    def reviewer(files):
        started.set()
        assert finish.wait(5)
        return successful(files)

    app = create_app(reviewer)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as threads:
        future = threads.submit(client.post, "/api/review" + params, files=[file("first.py")])
        try:
            assert started.wait(5)
            busy = client.post("/api/review", files=[file("second.py")])
            assert busy.status_code == 409
            assert busy.json()["error"]["code"] == "review_busy"
        finally:
            finish.set()
        assert future.result(timeout=5).status_code == 200
        assert client.post("/api/review", files=[file("third.py")]).status_code == 200


def test_batch_error_preserves_upload_rejections_and_releases_gate():
    def fail(files):
        raise RuntimeError("demo failure")

    with TestClient(create_app(fail)) as client:
        response = client.post("/api/review", files=[file("sample.py"), file("notes.txt")])
        assert [item["status"] for item in response.json()["files"]] == ["error", "rejected"]
        second = client.post("/api/review", files=[file("sample.py")])
        assert second.status_code == 200


def test_mixed_five_files_stream_progress_and_keep_rejection_reasons():
    notebook = b'{"nbformat":4,"cells":[{"cell_type":"code","source":"print(undefined_name)"}]}'
    files = [
        file("long.py", b"# comment\n" * 1100 + b"import os\n"),
        file("large.py", b"#" * (MAX_FILE_BYTES + 1)),
        file("valid.ipynb", notebook),
        file("broken.ipynb", b"{"),
        file("clean.ipynb", notebook.replace(b"undefined_name", b"1")),
    ]
    with TestClient(create_app()) as client:
        response = client.post("/api/review?stream=true&include_docx=true", files=files)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-ndjson")
        events = [json.loads(line) for line in response.text.splitlines()]
        assert [(event["event"], event.get("file_id")) for event in events] == [
            ("checking", 1), ("phase", 1), ("file_done", 1), ("file_done", 2),
            ("checking", 3), ("phase", 3), ("file_done", 3), ("file_done", 4),
            ("checking", 5), ("phase", 5), ("file_done", 5), ("word", None), ("result", None),
        ]
        report = events[-1]["report"]
        assert [item["status"] for item in report["files"]] == [
            "reviewed", "rejected", "reviewed", "rejected", "reviewed",
        ]
        assert report["files"][0]["findings"][0]["line_start"] == 1101
        completed = [event["file"] for event in events if event["event"] == "file_done"]
        assert completed == report["files"]
        assert completed[1]["message"] == "Файл превышает 256 КиБ."
        assert completed[3]["message"] == "Не удалось прочитать JSON ноутбука."
        assert report["docx_base64"]
        assert client.post("/api/review", files=[file("next.py")]).status_code == 200


def test_history_stream_attaches_one_word_document_per_checked_file():
    with TestClient(create_app(successful)) as client:
        response = client.post("/api/review?stream=true&include_docx=true&history=true", files=[
            file("first.py"), file("ignored.txt"), file("third.py"),
        ])
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    completed = [event for event in events if event["event"] == "file_done"]
    assert [event["status"] for event in completed] == ["reviewed", "rejected", "reviewed"]
    assert "docx_base64" not in completed[1]

    def headings(encoded):
        document = Document(BytesIO(b64decode(encoded, validate=True)))
        return [item.text for item in document.paragraphs if item.style.name == "Heading 1"]

    assert headings(completed[0]["docx_base64"]) == ["1. first.py"]
    assert headings(completed[2]["docx_base64"]) == ["1. third.py"]
    assert headings(events[-1]["report"]["docx_base64"]) == ["1. first.py", "2. ignored.txt", "3. third.py"]


def test_failed_files_are_retried_once_and_do_not_abort_other_files():
    attempts = []

    def reviewer(files):
        name = files[0].filename
        attempts.append(name)
        if name == "failed.py" or (name == "retry.py" and attempts.count(name) == 1):
            raise ValueError("simulated per-file failure")
        return successful(files)

    with TestClient(create_app(reviewer)) as client:
        response = client.post("/api/review?stream=true", files=[
            file("first.py"), file("failed.py"), file("retry.py"), file("last.py"),
        ])
    events = [json.loads(line) for line in response.text.splitlines()]
    assert attempts == ["first.py", "failed.py", "failed.py", "retry.py", "retry.py", "last.py"]
    assert [item["file_id"] for item in events if item["event"] == "retrying"] == [2, 3]
    results = events[-1]["report"]["files"]
    assert [item["status"] for item in results] == ["reviewed", "error", "reviewed", "reviewed"]
    assert "Повторная попытка тоже не удалась" in results[1]["message"]


def test_word_export_error_keeps_analysis(monkeypatch):
    def fail(results):
        raise OSError("simulated Word export failure")

    monkeypatch.setattr("backend.review_service.make_word_report", fail)
    with TestClient(create_app(successful)) as client:
        response = client.post("/api/review?include_docx=true", files=[file("report.py")])
    assert response.status_code == 200
    report = response.json()
    assert report["files"][0]["status"] == "reviewed"
    assert "docx_base64" not in report
    assert "Не удалось сформировать Word-отчёт" in report["docx_error"]
