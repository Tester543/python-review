from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import sys
from time import monotonic, sleep

from docx import Document
import httpx2


def wait_until_ready(client: httpx2.Client) -> None:
    """Дождаться ответа контейнера в пределах таймаута."""
    deadline = monotonic() + 20
    while monotonic() < deadline:
        try:
            response = client.get("/healthz", timeout=1)
            if response.status_code == 200 and response.json() == {"status": "ok"}:
                return
        except httpx2.TransportError:
            pass
        sleep(0.25)
    raise RuntimeError("The application did not become ready.")


def check_application(address: str) -> None:
    """Проверить загрузку файлов, события и Word через HTTP."""
    examples = Path(__file__).resolve().parents[1] / "examples"
    names = ("orders.py", "notebook.ipynb", "clean.py", "broken.ipynb")
    sources = [(examples / name).read_bytes() for name in names[:3]] + [b"{"]
    files = [("files", (name, source)) for name, source in zip(names, sources, strict=True)]

    with httpx2.Client(base_url=address, timeout=15) as client:
        wait_until_ready(client)
        page = client.get("/")
        page.raise_for_status()
        assert "Проверка Python-кода" in page.text
        for path in ("/assets/app.js", "/assets/styles.css"):
            client.get(path).raise_for_status()
        assert "post" in client.get("/openapi.json").json()["paths"]["/api/review"]

        with client.stream("POST", "/api/review?stream=true&include_docx=true", files=files) as response:
            response.raise_for_status()
            assert response.headers["content-type"].startswith("application/x-ndjson")
            events = [json.loads(line) for line in response.iter_lines()]

    assert events[0]["event"] == "checking"
    assert events[-2]["event"] == "word" and events[-1]["event"] == "result"
    report = events[-1]["report"]
    assert [item["filename"] for item in report["files"]] == list(names)
    assert [item["status"] for item in report["files"]] == ["reviewed", "reviewed", "reviewed", "rejected"]
    assert [len(item["findings"]) for item in report["files"]] == [4, 2, 0, 0]
    assert "JSON" in report["files"][3]["message"]
    document = Document(BytesIO(b64decode(report["docx_base64"], validate=True)))
    headings = [paragraph.text for paragraph in document.paragraphs if paragraph.style.name == "Heading 1"]
    assert headings == [f"{index}. {name}" for index, name in enumerate(names, 1)]
    print(f"HTTP, progress and Word passed for {len(headings)} files.")


if __name__ == "__main__":
    check_application(sys.argv[1])
