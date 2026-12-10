import ast
from io import BytesIO
import json

import pytest

from pipeline import knowledge, qwen


def test_catalog_has_fifty_distinct_cached_cards():
    knowledge.load_cards.cache_clear()
    cards = knowledge.load_cards()
    assert len(cards) == len({card.id for card in cards}) == 50
    assert all(card.title and card.check and card.control for card in cards)
    assert knowledge.load_cards() is cards
    node_signals = {f"node:{name.lower()}" for name, value in vars(ast).items() if isinstance(value, type)}
    assert all(signal in node_signals for card in cards for group in card.match for signal in group
               if signal.startswith("node:"))


@pytest.mark.parametrize(("snippet", "expected"), [
    ("def active(start, end, now):\n    return start <= now <= end", "inclusive-end"),
    ("def read(d, k):\n    return d.get(k) or 5", "zero-lost-in-cache"),
    ("def remove(d, k):\n    value = d.pop(k)\n    return value is not None", "pop-missing"),
    ("def reserve(stock, key, n):\n    stock[key] -= n\n    return stock[key] >= 0", "stock-partial-mutation"),
    ("def pair(keys, values):\n    return dict(zip(keys, values))", "zip-truncation"),
])
def test_search_picks_relevant_cards(snippet, expected):
    assert knowledge.select_cards(snippet)[0].id == expected


@pytest.mark.parametrize("snippet", [
    "def active(start, end, now):\n    return start <= now < end",
    "def read(d, k):\n    return d.get(k, 5)",
    "def remove(d, k):\n    value = d.pop(k, None)\n    return value is not None",
    "def pair(keys, values):\n    return dict(zip(keys, values, strict=True))",
    "x = 1  # doctest: active, zip, pop",
    "def unfinished(",
])
def test_search_returns_no_context_without_evidence(snippet):
    assert knowledge.context_for(snippet) == ""


def test_context_is_bounded_even_when_many_patterns_match():
    source = """def process(start, end, now, d, k):
        if start <= now <= end:
            value = d.pop(k)
            return value is not None
        return d.get(k) or 5
    """
    cards = knowledge.select_cards(source)
    context = knowledge.context_for(source)
    assert len(cards) == 2
    assert 0 < len(context) <= knowledge.MAX_CONTEXT_CHARS
    assert all(card.title in context and card.control in context for card in cards)


@pytest.mark.parametrize("mode", ["enabled", "disabled", "unavailable"])
def test_qwen_receives_reference_context_and_has_a_plain_fallback(monkeypatch, mode):
    payloads = []

    def ollama(request, timeout):
        payloads.append(json.loads(request.data))
        return BytesIO(b'{"response":"{\\"findings\\":[]}"}')

    def missing_catalog(_):
        raise FileNotFoundError

    monkeypatch.setattr(qwen, "urlopen", ollama)
    monkeypatch.setenv("REVIEW_RAG", "0" if mode == "disabled" else "1")
    if mode == "unavailable":
        monkeypatch.setattr(qwen, "context_for", missing_catalog)

    fragment = qwen.Fragment(None, 9, ["return cache.get(key) or 5"])
    assert qwen.request_findings("http://ollama", fragment, []) == []
    payload, = payloads
    assert "9: return cache.get(key) or 5" in payload["prompt"]
    assert ("Допустимый ноль" in payload["system"]) is (mode == "enabled")
    if mode != "enabled":
        assert payload["system"] == qwen.PROMPT
