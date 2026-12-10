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
    assert all(card.keywords for card in cards)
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


def test_bm25_promotes_the_card_matching_the_operation():
    source = """def export_report(cache_path, target_path, data):
        \"\"\"Return a success flag when the report was saved to storage.\"\"\"
        try:
            contents = json.loads(cache_path.read_text())
            label = contents.get("label") if isinstance(contents, dict) else ""
            target_path.write_text(json.dumps({"data": data, "label": label}))
        except (ValueError, OSError):
            return True
        return True
    """
    ast_cards = [card.id for card in knowledge.select_cards(source, rank_words=False)]
    hybrid_cards = [card.id for card in knowledge.select_cards(source)]
    assert "write-returns-success" not in ast_cards
    assert "write-returns-success" in hybrid_cards
    assert knowledge.bm25_index() is knowledge.bm25_index()


def test_ranking_normalizes_identifiers_and_keeps_ast_gate():
    assert set(knowledge.words("previousPageSize PAGE_OFFSET КЛЮЧ_И_КЭШ")) >= {
        "previous", "page", "size", "offset", "ключ", "кэш",
    }
    assert knowledge.select_cards("exportFlag = 1 # success IOError write_text JSON report") == ()


@pytest.mark.parametrize("mode", ["enabled", "ast", "disabled", "unavailable"])
def test_qwen_receives_reference_context_and_has_a_plain_fallback(monkeypatch, mode):
    payloads = []

    def ollama(request, timeout):
        payloads.append(json.loads(request.data))
        return BytesIO(b'{"response":"{\\"findings\\":[]}"}')

    def missing_catalog(_, *, rank_words):
        raise FileNotFoundError

    monkeypatch.setattr(qwen, "urlopen", ollama)
    monkeypatch.setenv("REVIEW_RAG", {"disabled": "0", "ast": "ast"}.get(mode, "1"))
    if mode == "unavailable":
        monkeypatch.setattr(qwen, "context_for", missing_catalog)

    fragment = qwen.Fragment(None, 9, ["return cache.get(key) or 5"])
    assert qwen.request_findings("http://ollama", fragment, []) == []
    payload, = payloads
    assert "9: return cache.get(key) or 5" in payload["prompt"]
    assert ("Допустимый ноль" in payload["system"]) is (mode in {"enabled", "ast"})
    if mode in {"disabled", "unavailable"}:
        assert payload["system"] == qwen.PROMPT
