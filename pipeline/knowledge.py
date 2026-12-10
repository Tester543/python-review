import ast
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
from textwrap import dedent


CATALOG = Path(__file__).with_name("review_cards.json")
MAX_CARDS = 2
MAX_CONTEXT_CHARS = 850


@dataclass(frozen=True, slots=True)
class Card:
    id: str
    title: str
    match: tuple[frozenset[str], ...]
    check: str
    control: str


@lru_cache(maxsize=1)
def load_cards() -> tuple[Card, ...]:
    raw = json.loads(CATALOG.read_text(encoding="utf-8"))
    cards = tuple(
        Card(item["id"], item["title"], tuple(map(frozenset, item["match"])), item["check"], item["control"])
        for item in raw
    )
    if len({card.id for card in cards}) != len(cards) or any(
        not card.match or any(len(group) < 2 for group in card.match) for card in cards
    ):
        raise ValueError("Invalid review card catalog")
    return cards


def qualified_name(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def python_signals(source: str) -> set[str]:
    try:
        tree = ast.parse(dedent(source))
    except (SyntaxError, RecursionError):
        return set()

    signals = set()
    nodes = list(ast.walk(tree))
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


def select_cards(source: str) -> tuple[Card, ...]:
    signals = python_signals(source)
    if not signals:
        return ()
    ranked = []
    for card in load_cards():
        matches = [
            sum(4 if signal.startswith("shape:") else 2 if signal.startswith(("call:", "method:")) else 1
                for signal in group)
            for group in card.match if group <= signals
        ]
        if matches:
            ranked.append((max(matches), card.id, card))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    return tuple(card for _, _, card in ranked[:MAX_CARDS])


def context_for(source: str) -> str:
    entries = []
    used = 0
    for card in select_cards(source):
        entry = f"{card.title} — {card.check} Контроль: {card.control}"
        if used + len(entry) + 1 <= MAX_CONTEXT_CHARS:
            entries.append(entry)
            used += len(entry) + 1
    return "\n".join(entries)
