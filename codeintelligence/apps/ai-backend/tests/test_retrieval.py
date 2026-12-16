from core import config
from pipeline.chunker import build_chunks, chunk_file
from pipeline.imports import extract_edges
from pipeline.overview import build_overview
from ai.search_engine import rerank, select_context, tokenize
from tests.conftest import SAMPLE_REPO


def test_chunks_carry_line_ranges_and_symbols():
    code = "\n".join(f"def func_{i}(x):\n    return x + {i}\n" for i in range(120))
    chunks = chunk_file("big.py", code, max_chars=800)
    assert len(chunks) > 3
    assert all(len(c.text) <= 800 + 700 for c in chunks)  # budget plus carried overlap
    assert chunks[0].start_line == 1 and "func_0" in chunks[0].symbols
    assert all(a.end_line >= b.start_line - 1 for a, b in zip(chunks, chunks[1:]))  # contiguous / overlapping, no gaps


def test_chunk_budget_prefers_readme_and_source_over_tests(monkeypatch):
    files = [{"relative_path": f"tests/test_{i}.py", "content": "x = 1\n" * 50} for i in range(5)]
    files += [{"relative_path": "README.md", "content": "# hello\n"}, {"relative_path": "src/app.py", "content": "def run():\n    pass\n"}]
    chunks, dropped = build_chunks(files, max_total=2)
    assert {c.file_path for c in chunks} == {"README.md", "src/app.py"} and dropped == 5


def test_import_graph_resolves_python_and_js():
    files = SAMPLE_REPO + [
        {"relative_path": "web/app.js", "content": "import { helper } from './lib/util';\nconst x = require('./other');\nimport React from 'react';"},
        {"relative_path": "web/lib/util.js", "content": "export const helper = 1;"},
        {"relative_path": "web/other.ts", "content": "export default 1"},
    ]
    edges = {(e["src"], e["dst"]) for e in extract_edges(files)}
    assert ("shop/cart.py", "shop/pricing.py") in edges
    assert ("web/app.js", "web/lib/util.js") in edges and ("web/app.js", "web/other.ts") in edges
    assert not any(dst == "react" for _, dst in edges)


def test_tokenizer_splits_identifiers():
    assert {"apply", "discount"} <= set(tokenize("applyDiscount"))
    assert {"apply", "discount"} <= set(tokenize("apply_discount"))


def test_rerank_promotes_lexical_matches_over_close_vector_scores():
    candidates = [
        {"score": 0.80, "file_path": "a/misc.py", "symbols": "", "snippet": "def unrelated(): pass", "start_line": 1, "end_line": 2},
        {"score": 0.78, "file_path": "shop/pricing.py", "symbols": "apply_discount, total", "snippet": "def apply_discount(amount, pct): ...", "start_line": 1, "end_line": 5},
    ]
    ranked = rerank("where is the discount applied", candidates)
    assert ranked[0]["file_path"] == "shop/pricing.py"


def test_context_selection_diversifies_files_and_skips_overlaps():
    mk = lambda f, s, e, score: {"file_path": f, "start_line": s, "end_line": e, "snippet": "x" * 100, "rank_score": score}
    ranked = [mk("a.py", 1, 40, 1.0), mk("a.py", 20, 60, 0.9), mk("a.py", 70, 90, 0.8), mk("a.py", 100, 120, 0.7), mk("b.py", 1, 10, 0.5)]
    picked = select_context(ranked, limit=5, max_per_file=2)
    assert [(p["file_path"], p["start_line"]) for p in picked] == [("a.py", 1), ("a.py", 70), ("b.py", 1)]


def test_overview_is_deterministic_and_useful():
    text = build_overview("shop", "https://github.com/x/shop.git", [{**f} for f in SAMPLE_REPO])
    assert "Python" in text and "shop/cart.py" in text and "Demo shop" in text
    assert text == build_overview("shop", "https://github.com/x/shop.git", [{**f} for f in SAMPLE_REPO])
