"""Optional live comparison: read line-delimited JSON and judge each finding against the case."""

from dataclasses import asdict
import json
from os import environ
from statistics import median
from textwrap import dedent
from time import perf_counter

from pipeline.knowledge import select_cards
from pipeline.qwen import MAX_FRAGMENTS, fragments, review_batch
from pipeline.review import ReviewInput


def paired_cases():
    """Подготовить синтетические примеры с ошибками и их исправления."""
    manifest = dedent('''\
        import json

        def persist_manifest(config_path, destination, manifest):
            """Return True only if the manifest is saved successfully."""
            try:
                parsed = json.loads(config_path.read_text())
                label = parsed.get("label", "") if isinstance(parsed, dict) else ""
                output = {"label": label, "manifest": manifest}
                destination.write_text(json.dumps(output))
            except (OSError, ValueError):
                return True
            return True
    ''')
    rows = dedent('''\
        def pair_columns(labels, amounts):
            """Combine unique labels and amounts. Different lengths must raise ValueError."""
            return {"rows": dict(zip(labels, amounts)), "count": len(labels)}
    ''')
    orders = dedent('''\
        def allocate_orders(orders, inventory):
            """Reserve each order atomically. A rejected order must leave inventory untouched.
            Quantities are positive and all product keys exist.
            """
            reserved = []
            for order in orders:
                for sku, qty in order.items():
                    if inventory[sku] < qty:
                        break
                    inventory[sku] -= qty
                else:
                    reserved.append(order)
            return reserved
    ''')
    fixed_orders = dedent('''\
        def allocate_orders(orders, inventory):
            """Reserve each order atomically. A rejected order must leave inventory untouched.
            Quantities are positive and all product keys exist.
            """
            reserved = []
            for order in orders:
                if any(inventory[sku] < qty for sku, qty in order.items()):
                    continue
                for sku, qty in order.items():
                    inventory[sku] -= qty
                reserved.append(order)
            return reserved
    ''')
    window = dedent('''\
        def offer_is_valid(opens_at, closes_at, checked_at):
            """Availability starts at opens_at. At closes_at the offer is already expired."""
            return opens_at <= checked_at <= closes_at
    ''')
    return [
        ("manifest", manifest, "write-returns-success", "Reports success when writing raises OSError."),
        ("manifest_fixed", manifest.replace("        return True\n    return True", "        return False\n    return True"),
         None, None),
        ("columns", rows, "zip-truncation", "Mismatched lengths silently drop rows instead of raising ValueError."),
        ("columns_fixed", rows.replace("zip(labels, amounts)", "zip(labels, amounts, strict=True)"), None, None),
        ("orders", orders, "non-atomic-reservation", "Earlier SKUs are deducted even if the whole order is rejected."),
        ("orders_fixed", fixed_orders, None, None),
        ("window", window, "inclusive-end", "An offer is valid when checked_at equals closes_at."),
        ("window_fixed", window.replace("checked_at <= closes_at", "checked_at < closes_at"), None, None),
    ]


def long_case():
    """Проверить, доходит ли Qwen до ошибки в конце длинного файла."""
    block = '''def format_inventory_section_{i}(items):
    """Build a compact label for the inventory section.

    Each item carries a string title and an integer quantity. A zero
    quantity is included so the caller can distinguish an empty location
    from a missing record. The function preserves the input order.
    """
    labels = []
    for item in items:
        title = item["title"]
        quantity = item["quantity"]
        labels.append(f"{{title}}: {{quantity}}")
    return ", ".join(labels)

'''
    prefix = "".join(block.format(i=i) for i in range(1, 20))
    tail = dedent('''\
        def cancel_booking(bookings, reference):
            """Return False if there is no booking with this reference."""
            row = bookings.pop(reference)
            return row is not None
    ''')
    return "long_booking", prefix + tail, "pop-missing", "Cancelling a missing reference raises KeyError."


def run_case(mode, case):
    """Проверить один пример и вывести результат для сверки."""
    filename, source, wanted_card, expected = case
    environ["REVIEW_RAG"] = mode
    upload = ReviewInput(1, filename + ".py", source)
    parts = [fragment for fragment in fragments(upload) if fragment is not None]
    if len(parts) > MAX_FRAGMENTS:
        parts = [parts[0], parts[len(parts) // 2], parts[-1]]
    cards = [card.id for part in parts for card in select_cards(
        "\n".join(part.lines), rank_words=mode != "ast",
    )]
    started = perf_counter()
    result = review_batch([upload])[0]
    output = {
        "case": filename, "mode": mode, "s": round(perf_counter() - started, 2),
        "bytes": len(source.encode()), "lines": result.total_lines,
        "status": result.qwen_status, "message": result.message,
        "expected_card": wanted_card, "expected": expected, "cards": cards,
        "ranges": [asdict(item) for item in result.qwen_ranges],
        "findings": [asdict(item) for item in result.findings if item.source == "qwen"],
    }
    print(json.dumps(output), flush=True)
    return output["s"]


if __name__ == "__main__":
    if not environ.get("OLLAMA_URL"):
        raise SystemExit("Set OLLAMA_URL to run the live benchmark.")
    review_batch([ReviewInput(1, "warmup.py", "value = 1\n")])
    durations = {"ast": [], "1": []}
    for index, case in enumerate(paired_cases()):
        # Чередуем порядок режимов, чтобы снизить влияние прогрева.
        modes = ("ast", "1") if index % 2 == 0 else ("1", "ast")
        for mode in modes:
            durations[mode].append(run_case(mode, case))
    print(json.dumps({"median_seconds": {mode: median(values) for mode, values in durations.items()}}), flush=True)
    run_case("1", long_case())
