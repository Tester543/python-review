"""Статическая проверка Python через Ruff и AST."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from dataclasses import dataclass, field, replace
from typing import Literal


Severity = Literal["high", "medium", "low"]
FileStatus = Literal["reviewed", "partial", "rejected", "error"]
Source = Literal["ruff", "demo", "qwen"]


@dataclass(frozen=True, slots=True)
class ReviewInput:
    """Подготовленный файл или кодовые ячейки одного ноутбука."""

    file_id: int
    filename: str
    text: str
    cells: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Finding:
    """Замечание с координатами, источником и объяснением."""

    line_start: int
    line_end: int
    severity: Severity
    source: Source
    observation: str
    risk: str
    recommendation: str
    rule: str | None = None
    cell: int | None = None
    evidence: str | None = None
    scenario: str | None = None
    expected: str | None = None
    actual: str | None = None


@dataclass(frozen=True, slots=True)
class LineRange:
    """Диапазон строк исходника или одной ячейки ноутбука."""

    line_start: int
    line_end: int
    cell: int | None = None


@dataclass(slots=True)
class FileResult:
    """Результат файла с доступными замечаниями и охватом проверки."""

    file_id: int
    filename: str
    status: FileStatus
    findings: list[Finding] = field(default_factory=list)
    message: str | None = None
    total_lines: int = 0
    ruff_status: Literal["not_run", "complete", "partial", "unavailable"] = "not_run"
    qwen_status: Literal["not_run", "disabled", "complete", "partial", "failed"] = "not_run"
    qwen_ranges: list[LineRange] = field(default_factory=list)


RUFF_RULES = {
    "F401": ("low", "Импорт не используется.",
             "Лишний импорт усложняет чтение файла и может требовать ненужную зависимость.",
             "Убрать импорт, если он не нужен для публичного API или побочного эффекта."),
    "F821": ("high", "Используется неопределённое имя.",
             "На этой ветке Python может выбросить NameError.",
             "Проверить написание имени и место, где оно должно определяться."),
    "B006": ("medium", "Параметру задан изменяемый объект по умолчанию.",
             "Вызовы без аргумента используют один объект, поэтому изменения могут сохраняться.",
             "Использовать None по умолчанию и создавать новый объект внутри функции."),
    "B012": ("high", "Управляющий оператор находится внутри finally.",
             "Он может подавить исключение, произошедшее при основной операции.",
             "Оставить в finally освобождение ресурсов, а возврат результата перенести ниже."),
    "B023": ("medium", "Функция захватывает переменную цикла.",
             "При отложенном вызове несколько функций могут прочитать последнее значение переменной.",
             "Зафиксировать текущее значение при создании функции."),
}
SYNTAX = (
    "high", "Синтаксическая ошибка Python.",
    "Файл не удастся запустить или импортировать.",
    "Проверить скобки, двоеточия и отступы в указанном участке.",
)
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


class RuffUnavailable(RuntimeError):
    """Ruff could not return a usable report."""


def ruff_findings(upload: ReviewInput, line_counts: dict[int | None, int]) -> list[Finding]:
    """Запустить Ruff и привязать его координаты к исходнику."""
    filename = upload.filename
    text = upload.text
    if upload.cells:
        filename = filename[:-len(".ipynb")] + ".ipynb"
        text = json.dumps({
            "nbformat": 4,
            "nbformat_minor": 4,
            "metadata": {},
            "cells": [
                {"cell_type": "code", "source": source, "metadata": {}, "execution_count": None, "outputs": []}
                for _, source in upload.cells
            ],
        })
    command = [
        sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache",
        "--select", ",".join(RUFF_RULES), "--output-format", "json",
        f"--stdin-filename={filename}", "-",
    ]
    try:
        result = subprocess.run(
            command, input=text, capture_output=True, encoding="utf-8", timeout=15,
        )
        if result.returncode not in (0, 1):
            raise RuffUnavailable("Ruff завершился с ошибкой.")
        diagnostics = json.loads(result.stdout)
        if not isinstance(diagnostics, list):
            raise RuffUnavailable("Ruff вернул ответ неожиданного формата.")
        findings = []
        for item in diagnostics:
            rule = item["code"]
            if rule != "invalid-syntax" and rule not in RUFF_RULES:
                continue
            cell = None
            if upload.cells:
                position = item.get("cell")
                if not isinstance(position, int) or not 1 <= position <= len(upload.cells):
                    raise RuffUnavailable("Ruff не вернул номер ячейки.")
                # Номер Ruff относится к сокращённому списку ячеек.
                cell = upload.cells[position - 1][0]
            line_count = line_counts[cell]
            row = item["location"]["row"]
            end_location = item.get("end_location") or item["location"]
            end = min(line_count, max(row, end_location["row"]))
            if rule == "invalid-syntax":
                row = min(row, line_count)
            if not 1 <= row <= end <= line_count:
                continue
            severity, observation, risk, recommendation = SYNTAX if rule == "invalid-syntax" else RUFF_RULES[rule]
            findings.append(Finding(row, end, severity, "ruff", observation, risk, recommendation, rule, cell))
        return findings
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        raise RuffUnavailable("Ruff не вернул диагностические данные.") from error


def demo_findings(tree: ast.AST) -> list[Finding]:
    """Найти пустые обработчики исключений в AST."""
    findings = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
            findings.append(Finding(
                node.lineno, node.body[0].lineno, "medium", "demo",
                "Попавшее в эту ветку исключение подавляется пустым обработчиком.",
                "Вызывающий код может продолжить работу без информации о сбое.",
                "Явно задать поведение при ожидаемой ошибке или передать исключение вызывающему коду.",
            ))
    return findings


def review_file(upload: ReviewInput) -> FileResult:
    """Проверить весь вход Ruff и встроенными правилами."""
    sources = upload.cells or ((None, upload.text),)
    line_counts = {cell: source.removesuffix("\n").count("\n") + 1 for cell, source in sources}
    status: FileStatus = "reviewed"
    message = None
    ruff_status = "complete"
    try:
        findings = ruff_findings(upload, line_counts)
    except RuffUnavailable:
        findings = []
        status = "partial"
        ruff_status = "unavailable"
        message = "Ruff недоступен. Выполнена только проверка простыми правилами."

    deep_syntax = False
    for cell, source in sources:
        try:
            tree = ast.parse(source, filename=upload.filename)
        except SyntaxError as error:
            # Ruff handles IPython magics and notebook syntax diagnostics.
            if cell is None and not any(item.rule == "invalid-syntax" for item in findings):
                row = min(line_counts[cell], max(1, error.lineno or 1))
                findings.append(Finding(row, row, SYNTAX[0], "demo", *SYNTAX[1:]))
        except RecursionError:
            deep_syntax = True
        else:
            findings.extend(replace(item, cell=cell) for item in demo_findings(tree))
    if deep_syntax:
        status = "partial"
        detail = "Проверка простыми правилами остановлена из-за глубины синтаксиса."
        message = f"{message} {detail}" if message else detail

    findings = sorted(
        {item for item in findings if 1 <= item.line_start <= item.line_end <= line_counts[item.cell]},
        key=lambda item: (SEVERITY_ORDER[item.severity], item.cell or 0, item.line_start, item.line_end, item.rule or ""),
    )
    if any(item.rule == "invalid-syntax" for item in findings):
        status = "partial"
        ruff_status = "partial"
        message = (
            "Синтаксическая ошибка в ноутбуке. Ruff мог пропустить замечания в других ячейках."
            if upload.cells else "Синтаксическая ошибка. Часть проверок могла не выполниться."
        )
    if not findings and status == "reviewed":
        message = "Базовые проверки замечаний не нашли."
    return FileResult(
        upload.file_id, upload.filename, status, findings, message,
        total_lines=sum(line_counts.values()), ruff_status=ruff_status,
    )


def review_batch(files: list[ReviewInput]) -> list[FileResult]:
    """Вернуть статический результат для каждого файла по порядку."""
    return [review_file(upload) for upload in files]
