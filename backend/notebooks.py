"""Извлечение Python-кода из ноутбуков Jupyter."""

import json


def code_cells(text: str) -> tuple[tuple[int, str], ...]:
    """Вернуть непустые кодовые ячейки с исходными номерами."""
    try:
        notebook = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise ValueError("Не удалось прочитать JSON ноутбука.") from error
    if not isinstance(notebook, dict) or notebook.get("nbformat") != 4:
        raise ValueError("Ожидается ноутбук Jupyter формата 4.")
    cells = notebook.get("cells")
    if not isinstance(cells, list):
        raise ValueError("В ноутбуке нет списка ячеек.")

    metadata = notebook.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("Повреждены метаданные ноутбука.")
    for section, key in (("language_info", "name"), ("kernelspec", "language")):
        info = metadata.get(section)
        language = info.get(key) if isinstance(info, dict) else None
        language = language.strip() if isinstance(language, str) else ""
        if language and language.lower() not in {"python", "python3"}:
            label = "C++" if language.lower() == "c++" else language[:50]
            if not label.isprintable():
                raise ValueError("Указан неподдерживаемый язык. Загрузите ноутбук Python.")
            raise ValueError(f"Язык ноутбука — {label}. Для проверки загрузите ноутбук Python.")

    code = []
    for number, cell in enumerate(cells, 1):
        if not isinstance(cell, dict):
            raise ValueError("Повреждена структура ячеек ноутбука.")
        if cell.get("cell_type") != "code":
            continue
        source = cell.get("source")
        if isinstance(source, list) and all(isinstance(line, str) for line in source):
            source = "".join(source)
        if not isinstance(source, str) or "\x00" in source:
            raise ValueError("Повреждён исходный код ячейки.")
        try:
            source.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("Повреждён исходный код ячейки.") from error
        if source.strip():
            code.append((number, source.replace("\r\n", "\n").replace("\r", "\n")))
    if not code:
        raise ValueError("В ноутбуке нет непустых кодовых ячеек.")
    return tuple(code)
