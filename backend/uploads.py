"""Лимиты загрузки и подготовка входных файлов к проверке."""

from asyncio import timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import PurePosixPath

from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

from backend.notebooks import code_cells
from pipeline.review import FileResult, ReviewInput


MAX_FILES = 5
MAX_FILE_BYTES = 256 * 1024
MAX_REQUEST_BYTES = 2 * 1024 * 1024
UPLOAD_TIMEOUT = 30


class RequestTooLarge(MultiPartException):
    """Размер всего HTTP-запроса превысил лимит загрузки."""

    pass


async def limited_body(request: Request) -> AsyncIterator[bytes]:
    """Считать общий размер формы по мере получения тела запроса."""
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_REQUEST_BYTES:
            raise RequestTooLarge("Upload exceeds the request size limit.")
        yield chunk


@asynccontextmanager
async def upload_form(request: Request) -> AsyncIterator[FormData]:
    """Разобрать форму с лимитами и закрыть временные файлы."""
    parser = MultiPartParser(request.headers, limited_body(request), max_files=MAX_FILES, max_fields=0)
    async with timeout(UPLOAD_TIMEOUT):
        form = await parser.parse()
    try:
        yield form
    finally:
        await form.close()


def display_name(filename: str | None, file_id: int) -> str:
    """Взять имя из пути или подставить позицию файла."""
    name = PurePosixPath((filename or "").replace("\\", "/")).name.strip()
    return name or f"Файл {file_id}"


async def prepare_upload(
    upload: UploadFile, file_id: int
) -> ReviewInput | FileResult:
    """Подготовить исходник или вернуть причину пропуска файла."""
    filename = display_name(upload.filename, file_id)
    extension = PurePosixPath(filename).suffix.lower()
    if extension not in {".py", ".ipynb"}:
        return FileResult(file_id, filename, "rejected", message="Выберите файл .py или .ipynb.")

    try:
        # Дополнительный байт отличает превышение от точного лимита.
        raw = await upload.read(MAX_FILE_BYTES + 1)
    except OSError:
        return FileResult(file_id, filename, "rejected", message="Не удалось прочитать файл.")
    if len(raw) > MAX_FILE_BYTES:
        return FileResult(file_id, filename, "rejected", message=f"Файл превышает {MAX_FILE_BYTES // 1024} КиБ.")

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return FileResult(file_id, filename, "rejected", message="Сохраните файл как текст в UTF-8.")
    if "\x00" in text:
        return FileResult(file_id, filename, "rejected", message="Сохраните файл как текст в UTF-8.")
    if extension == ".ipynb":
        try:
            cells = code_cells(text)
        except ValueError as error:
            return FileResult(file_id, filename, "rejected", message=str(error))
        return ReviewInput(file_id, filename, "", cells)
    if not text.strip():
        return FileResult(file_id, filename, "rejected", message="В файле нет кода.")

    return ReviewInput(file_id, filename, text.replace("\r\n", "\n").replace("\r", "\n"))
