"""Выполнение проверки и сбор результатов по файлам."""

from base64 import b64encode
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict, replace
import logging
from os import environ
from time import perf_counter

from starlette.concurrency import run_in_threadpool

from backend.word_report import make_word_report
from pipeline.qwen import review_batch, review_steps
from pipeline.review import FileResult, ReviewInput


Reviewer = Callable[[list[ReviewInput]], list[FileResult]]
logger = logging.getLogger("uvicorn.error")


async def review_events(
    prepared: list[ReviewInput | FileResult], reviewer: Reviewer, include_docx: bool, started: float,
    *, history: bool = False,
) -> AsyncIterator[dict]:
    """Проверить подготовленный пакет и выдавать результаты сразу."""
    results = []
    for item in prepared:
        details = {"file_id": item.file_id, "total": len(prepared), "filename": item.filename}
        if isinstance(item, FileResult):
            result = item
        else:
            for attempt in (1, 2):
                phase = "checking" if attempt == 1 else "retrying"
                logger.info("review stage=%s file=%s/%s", phase, item.file_id, len(prepared))
                yield {"event": phase, **details}
                try:
                    if reviewer is review_batch:
                        # Анализ выполняется вне цикла событий API.
                        steps = review_steps(item)
                        step = await run_in_threadpool(next, steps, None)
                        while isinstance(step, dict):
                            yield {"event": "phase", **details, **step}
                            step = await run_in_threadpool(next, steps, None)
                        result = step
                    else:
                        reviewed = await run_in_threadpool(reviewer, [item])
                        result = next((entry for entry in reviewed if entry.file_id == item.file_id), None)
                except Exception:
                    logger.exception("review stage=failed file=%s attempt=%s", item.file_id, attempt)
                    result = None
                if result is not None and result.status != "error":
                    break
            if result is None:
                result = FileResult(
                    item.file_id, item.filename, "error",
                    message="Внутренняя ошибка проверки файла. Повторная попытка тоже не удалась.",
                )
            elif result.status == "error":
                detail = result.message or "Проверка файла не завершилась."
                result = replace(result, message=f"{detail} Повторная попытка тоже не удалась.")
        logger.info("review stage=file_done file=%s/%s status=%s", item.file_id, len(prepared), result.status)
        results.append(result)
        completed = {
            "event": "file_done", **details, "status": result.status, "message": result.message,
            "file": asdict(result),
        }
        # Для локальной истории нужен отдельный Word по каждому файлу.
        if history and include_docx and result.status in ("reviewed", "partial"):
            try:
                docx = await run_in_threadpool(make_word_report, [result])
            except Exception:
                logger.exception("review stage=file_word_failed file=%s", item.file_id)
            else:
                completed["docx_base64"] = b64encode(docx).decode("ascii")
        yield completed

    mode = "qwen" if environ.get("OLLAMA_URL", "").strip() else "demo"
    payload = {"mode": mode, "files": [asdict(result) for result in results]}
    if include_docx:
        logger.info("review stage=word")
        yield {"event": "word"}
        try:
            docx = await run_in_threadpool(make_word_report, results)
        except Exception:
            logger.exception("review stage=word_failed")
            payload["docx_error"] = "Не удалось сформировать Word-отчёт. Результаты проверки доступны ниже."
        else:
            payload["docx_base64"] = b64encode(docx).decode("ascii")
    payload["elapsed_ms"] = round((perf_counter() - started) * 1000)
    logger.info("review stage=done files=%s elapsed_ms=%s", len(results), payload["elapsed_ms"])
    yield {"event": "result", "report": payload}
