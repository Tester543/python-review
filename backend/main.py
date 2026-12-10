"""HTTP-маршруты, статика и поток событий Python Review."""

from collections.abc import AsyncIterator
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from backend.review_service import Reviewer, review_events
from backend.uploads import MAX_FILES, MAX_REQUEST_BYTES, RequestTooLarge, prepare_upload, upload_form
from pipeline.qwen import review_batch


FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
ASSETS = ("styles.css", "history.js", "app.js")


def frontend_html() -> str:
    """Подставить версии ресурсов из хешей их содержимого."""
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    for name in ASSETS:
        version = sha256((FRONTEND / name).read_bytes()).hexdigest()[:12]
        html = html.replace(f"/assets/{name}", f"/assets/{name}?v={version}")
    return html


class ReviewStream(StreamingResponse):
    """Передавать события и удерживать слот до закрытия потока."""

    def __init__(self, events: AsyncIterator[dict], gate: Lock) -> None:
        self.gate = gate
        super().__init__(
            self.encode(events), media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
        )

    @staticmethod
    async def encode(events: AsyncIterator[dict]) -> AsyncIterator[str]:
        """Сериализовать каждое событие отдельной строкой JSON."""
        async for event in events:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Слот освобождается и при обрыве потока на стороне API.
            self.gate.release()


def problem(status: int, code: str, message: str) -> JSONResponse:
    """Вернуть ошибку в формате, который читает фронтенд."""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def create_app(reviewer: Reviewer = review_batch) -> FastAPI:
    """Создать API. Тесты могут подставить свой reviewer."""
    app = FastAPI(title="Ревью Python", version="0.1.0")
    gate = Lock()

    @app.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        return HTMLResponse(frontend_html(), headers={"Cache-Control": "no-cache"})

    @app.get("/healthz", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/api/review",
        summary="Проверить загруженные файлы Python",
        responses={
            400: {"description": "Ошибка формы"},
            408: {"description": "Истекло время загрузки"},
            409: {"description": "Проверка уже выполняется"},
            413: {"description": "Превышен общий размер запроса"},
        },
        openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["files"],
                "properties": {"files": {
                    "type": "array", "minItems": 1, "maxItems": MAX_FILES,
                    "items": {"type": "string", "format": "binary"},
                }},
            },
        }}}},
    )
    async def review(
        request: Request, include_docx: bool = False, stream: bool = False, history: bool = False,
    ) -> Response:
        if not gate.acquire(blocking=False):
            return problem(409, "review_busy", "Проверка уже выполняется.")

        started = perf_counter()
        streamed = False
        try:
            media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
            if media_type != "multipart/form-data":
                return problem(400, "invalid_form", "Отправьте файлы в форме загрузки.")
            try:
                async with upload_form(request) as form:
                    entries = form.multi_items()
                    if not entries:
                        return problem(400, "no_files", "Выберите хотя бы один файл .py или .ipynb.")
                    if any(name != "files" or not isinstance(value, UploadFile) for name, value in entries):
                        return problem(400, "invalid_form", "Передайте файлы в поле files.")
                    prepared = [
                        await prepare_upload(upload, file_id)
                        for file_id, (_, upload) in enumerate(entries, 1)
                    ]
            except RequestTooLarge:
                limit_mib = MAX_REQUEST_BYTES // (1024 * 1024)
                return problem(413, "upload_too_large", f"Общий размер загрузки превышает {limit_mib} МиБ. Уменьшите набор файлов.")
            except TimeoutError:
                return problem(408, "upload_timeout", "Загрузка заняла слишком много времени. Отправьте файлы ещё раз.")
            except ClientDisconnect:
                return problem(400, "upload_interrupted", "Загрузка была прервана. Отправьте файлы ещё раз.")
            except MultiPartException as error:
                if "too many files" in str(error).lower():
                    return problem(400, "too_many_files", "Выберите не больше 5 файлов.")
                return problem(400, "invalid_form", "Не удалось прочитать форму загрузки.")

            events = review_events(prepared, reviewer, include_docx, started, history=history and stream)
            if stream:
                # После возврата ответа слот принадлежит потоку.
                response = ReviewStream(events, gate)
                streamed = True
                return response
            async for event in events:
                if event["event"] == "result":
                    return JSONResponse(event["report"])
            return problem(500, "review_failed", "Проверка не завершилась. Запустите её ещё раз.")
        finally:
            if not streamed:
                gate.release()

    app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")
    return app


app = create_app()
