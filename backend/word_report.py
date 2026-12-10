"""Формирование Word-отчётов по результатам проверки."""

from datetime import UTC, datetime
from io import BytesIO
import re

from docx import Document
from docx.shared import Mm, Pt, RGBColor

from pipeline.qwen import MODEL
from pipeline.review import FileResult, Finding, LineRange


STATUSES = {
    "reviewed": "Проверен",
    "partial": "Частично проверен",
    "rejected": "Пропущен",
    "error": "Ошибка проверки",
}
SEVERITIES = {"high": "высокая", "medium": "средняя", "low": "низкая"}
INVALID_XML_CHARS = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def location(finding: Finding | LineRange) -> str:
    """Подписать строку или диапазон с учётом ячейки ноутбука."""
    if finding.line_start == finding.line_end:
        lines = f"Строка {finding.line_start}"
    else:
        lines = f"Строки {finding.line_start}–{finding.line_end}"
    return lines if finding.cell is None else f"Ячейка {finding.cell} · {lines.lower()}"


def make_word_report(files: list[FileResult]) -> bytes:
    """Собрать один DOCX для переданных результатов."""
    document = Document()
    document.core_properties.title = "Отчёт о проверке Python"
    document.core_properties.author = "Ревью Python"
    section = document.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = section.bottom_margin = Mm(20)
    section.left_margin = section.right_margin = Mm(22)

    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(5)
    document.styles["Title"].font.color.rgb = RGBColor(0, 0, 0)
    document.add_paragraph("Отчёт о проверке Python", style="Title")

    counts = {status: sum(file.status == status for file in files) for status in STATUSES}
    findings = sum(len(file.findings) for file in files)
    document.add_paragraph(
        f"Файлов — {len(files)}. Проверено полностью — {counts['reviewed']}. "
        f"Частично — {counts['partial']}. Пропущено — {counts['rejected']}. "
        f"Со сбоем — {counts['error']}. Замечаний — {findings}."
    )
    document.add_paragraph(datetime.now(UTC).strftime("%d.%m.%Y, %H:%M UTC"))
    if any(file.qwen_status in ("complete", "partial", "failed") for file in files):
        document.add_paragraph(f"Модель — {MODEL}")

    for number, file in enumerate(files, 1):
        # Имена и замечания становятся содержимым XML внутри DOCX.
        name = INVALID_XML_CHARS.sub("", file.filename)
        document.add_heading(f"{number}. {name}", level=1)
        status = document.add_paragraph(STATUSES[file.status])
        status.paragraph_format.keep_with_next = bool(file.message or file.findings)
        if file.ruff_status == "complete":
            document.add_paragraph(f"Ruff — весь код, {file.total_lines} стр.")
        elif file.ruff_status == "partial":
            document.add_paragraph("Ruff — частичная проверка из-за синтаксиса.")
        elif file.ruff_status == "unavailable":
            document.add_paragraph("Ruff — недоступен.")
        if file.qwen_ranges:
            ranges = [location(item) for item in file.qwen_ranges]
            document.add_paragraph(f"Qwen — {', '.join(ranges)}. Всего в исходнике {file.total_lines} стр.")
        elif file.qwen_status in ("failed", "partial"):
            document.add_paragraph("Qwen — нет проверенных диапазонов.")
        if file.message:
            document.add_paragraph(INVALID_XML_CHARS.sub("", file.message))
        for finding in file.findings:
            document.add_heading(location(finding), level=2)
            source = {"ruff": f"Ruff {finding.rule or ''}".strip(), "qwen": "Qwen", "demo": "Проверка Python"}[finding.source]
            context = document.add_paragraph(f"{source} · Важность {SEVERITIES[finding.severity]}")
            context.paragraph_format.keep_with_next = True
            for label, value in (
                ("Наблюдение", finding.observation),
                ("Цитата", finding.evidence),
                ("Риск", finding.risk),
                ("Сценарий", finding.scenario),
                ("Ожидалось", finding.expected),
                ("По оценке модели", finding.actual),
                ("Что проверить" if finding.source == "qwen" else "Рекомендация", finding.recommendation),
            ):
                if not value:
                    continue
                paragraph = document.add_paragraph()
                paragraph.add_run(f"{label} — ").bold = True
                paragraph.add_run(INVALID_XML_CHARS.sub("", value))
                paragraph.paragraph_format.keep_with_next = label not in ("Рекомендация", "Что проверить")

    content = BytesIO()
    document.save(content)
    return content.getvalue()
