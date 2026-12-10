"""Локальный поиск справочных карточек по AST и BM25."""

import ast
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from io import StringIO
import json
from keyword import iskeyword
from math import fsum, log1p
from pathlib import Path
import re
from textwrap import dedent
from tokenize import COMMENT, TokenError, generate_tokens


CATALOG = Path(__file__).with_name("review_cards.json")
MAX_CARDS = 2
MAX_CONTEXT_CHARS = 850
K1 = 1.2
B = 0.75
MAX_LEXICAL_BONUS = 4
CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
WORDS = re.compile(r"[^\W_]+")
COMMON_WORDS = frozenset("the and are from with this that for into function code input output "
                         "return returns result value self cls can when case если код при для или "
                         "что как это вход результат проверь проверка".split())


@dataclass(frozen=True, slots=True)
class Card:
    """Карточка с признаками поиска и подсказкой для Qwen."""

    id: str
    title: str
    match: tuple[frozenset[str], ...]
    check: str
    control: str
    keywords: str


@lru_cache(maxsize=1)
def load_cards() -> tuple[Card, ...]:
    """Прочитать каталог и сохранить его в кэше процесса."""
    raw = json.loads(CATALOG.read_text(encoding="utf-8"))
    cards = tuple(
        Card(item["id"], item["title"], tuple(map(frozenset, item["match"])), item["check"], item["control"],
             item["keywords"])
        for item in raw
    )
    if not cards or len({card.id for card in cards}) != len(cards) or any(
        not card.match or any(len(group) < 2 for group in card.match) for card in cards
    ):
        raise ValueError("Invalid review card catalog")
    return cards


def words(text: str) -> list[str]:
    """Разбить текст и составные идентификаторы на поисковые слова."""
    normalized = CAMEL_BOUNDARY.sub(" ", text).casefold().replace("ё", "е")
    return [word for word in WORDS.findall(normalized)
            if len(word) > 1 and not word.isdecimal() and word not in COMMON_WORDS and not iskeyword(word)]


@lru_cache(maxsize=1)
def bm25_index() -> tuple[dict[str, Counter[str]], dict[str, float], float]:
    """Кэшировать частоты слов, их веса и среднюю длину карточки."""
    documents = {
        card.id: Counter(words(f"{card.title} {card.check} {card.control} {card.keywords}"))
        for card in load_cards()
    }
    document_frequency = Counter(word for document in documents.values() for word in document)
    total = len(documents)
    idf = {word: log1p((total - count + 0.5) / (count + 0.5)) for word, count in document_frequency.items()}
    average_length = sum(document.total() for document in documents.values()) / total
    return documents, idf, average_length


def query_words(source: str, nodes: list[ast.AST]) -> set[str]:
    """Собрать слова из имён, комментариев и docstring."""
    try:
        labels = [token.string for token in generate_tokens(StringIO(source).readline) if token.type == COMMENT]
    except (IndentationError, TokenError):
        labels = []
    for node in nodes:
        if isinstance(node, ast.Name):
            labels.append(node.id)
        elif isinstance(node, ast.Attribute):
            labels.append(node.attr)
        elif isinstance(node, ast.arg):
            labels.append(node.arg)
        elif isinstance(node, ast.alias):
            labels.append(node.name)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            labels.append(ast.get_docstring(node) or "")
            if not isinstance(node, ast.Module):
                labels.append(node.name)
    return set(words(" ".join(labels)))


def bm25_score(card_id: str, query: set[str]) -> float:
    """Оценить совпадение поисковых слов с одной карточкой."""
    documents, idf, average_length = bm25_index()
    document = documents[card_id]
    length_factor = K1 * (1 - B + B * document.total() / average_length)
    return fsum(
        idf[word] * document[word] * (K1 + 1) / (document[word] + length_factor)
        for word in sorted(query & document.keys())
    )


def qualified_name(node: ast.AST) -> str:
    """Восстановить имя вызова из цепочки атрибутов."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def python_signals(nodes: list[ast.AST]) -> set[str]:
    """Извлечь конструкции Python, по которым отбираются карточки."""
    signals = set()
    async_names = {node.name for node in nodes if isinstance(node, ast.AsyncFunctionDef)}
    for node in nodes:
        signals.add(f"node:{type(node).__name__.lower()}")
        if isinstance(node, ast.Name):
            signals.add(f"name:{node.id.lower()}")
        elif isinstance(node, ast.Attribute):
            signals.add(f"attr:{node.attr.lower()}")
        elif isinstance(node, ast.Constant) and node.value is None:
            signals.add("value:none")
        elif isinstance(node, ast.Call):
            name = qualified_name(node.func)
            if name:
                signals.add(f"call:{name.lower()}")
            if isinstance(node.func, ast.Attribute):
                method = node.func.attr.lower()
                signals.add(f"method:{method}")
                if method == "pop" and len(node.args) == 1 and not node.keywords:
                    signals.add("shape:pop-one-argument")
            if name == "zip" and not any(k.arg == "strict" for k in node.keywords):
                signals.add("shape:zip-without-strict")
        elif isinstance(node, ast.Compare) and len(node.ops) >= 2 and all(
            isinstance(op, (ast.LtE, ast.GtE)) for op in node.ops
        ):
            signals.add("shape:inclusive-chain")
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and any(
            isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "get"
            for value in node.values
        ):
            signals.add("shape:get-or-fallback")
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript):
            signals.add("shape:update-item")
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
            signals.add("shape:alias-assignment")
        elif isinstance(node, ast.Slice) and node.step is not None:
            signals.add("shape:slice-step")
        elif isinstance(node, (ast.Try, ast.TryStar)) and node.finalbody:
            if any(isinstance(stmt, ast.Return) for stmt in node.finalbody):
                signals.add("shape:return-in-finally")
        elif isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.BoolOp):
            signals.add("shape:boolean-except")
        elif isinstance(node, ast.keyword) and node.arg == "default_factory":
            if isinstance(node.value, ast.Lambda) and isinstance(node.value.body, (ast.Name, ast.Attribute)):
                signals.add("shape:factory-returns-reference")
        elif isinstance(node, ast.AsyncFunctionDef):
            if any(
                isinstance(stmt, ast.Return)
                and isinstance(stmt.value, ast.Call)
                and qualified_name(stmt.value.func).rsplit(".", 1)[-1] in async_names
                for stmt in node.body
            ):
                signals.add("shape:async-returns-call")
    return signals


def select_cards(source: str, *, rank_words: bool = True) -> tuple[Card, ...]:
    """Отобрать карточки по AST и при rank_words добавить балл BM25."""
    source = dedent(source)
    try:
        nodes = list(ast.walk(ast.parse(source)))
    except (SyntaxError, RecursionError):
        return ()
    signals = python_signals(nodes)
    query = query_words(source, nodes) if rank_words else set()
    ranked = []
    for card in load_cards():
        matches = [
            sum(4 if signal.startswith("shape:") else 2 if signal.startswith(("call:", "method:")) else 1
                for signal in group)
            for group in card.match if group <= signals
        ]
        if matches:
            lexical = bm25_score(card.id, query) if query else 0.0
            # Ограничить вклад слов в итоговый балл.
            bonus = MAX_LEXICAL_BONUS * lexical / (lexical + 2)
            ranked.append((max(matches) + bonus, card.id, card))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    return tuple(card for _, _, card in ranked[:MAX_CARDS])


def context_for(source: str, *, rank_words: bool = True) -> str:
    """Включить в промпт только целые карточки в пределах лимита."""
    entries = []
    used = 0
    for card in select_cards(source, rank_words=rank_words):
        entry = f"{card.title} — {card.check} Контроль: {card.control}"
        if used + len(entry) + 1 <= MAX_CONTEXT_CHARS:
            entries.append(entry)
            used += len(entry) + 1
    return "\n".join(entries)
