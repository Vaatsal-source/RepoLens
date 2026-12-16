"""Best-effort import extraction so the graph can answer 'what depends on this file?'."""
import posixpath
import re

_PY_IMPORT_RE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import\s+([\w*, ()]+)|import\s+([\w., ]+))", re.M)
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|export\s+[^'"]*?\s+from\s+|require\(\s*|import\(\s*)['"]([^'"]+)['"]"""
)
_JS_EXTS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")


def extract_edges(files: list) -> list:
    """files: [{'relative_path','content'}] -> [{'src','dst'}] for imports that resolve inside the repo."""
    paths = {f["relative_path"] for f in files}
    py_modules = {}
    for p in paths:
        if p.endswith(".py"):
            mod = p[:-3].replace("/", ".")
            py_modules[mod] = p
            if mod.endswith(".__init__"):
                py_modules[mod[: -len(".__init__")]] = p

    edges = set()
    for f in files:
        src, content = f["relative_path"], f["content"]
        if src.endswith(".py"):
            for dst in _python_targets(src, content, py_modules):
                edges.add((src, dst))
        elif src.endswith(_JS_EXTS) or src.endswith((".vue", ".svelte")):
            for spec in _JS_IMPORT_RE.findall(content):
                dst = _resolve_js(src, spec, paths)
                if dst:
                    edges.add((src, dst))
    return [{"src": a, "dst": b} for a, b in sorted(edges) if a != b]


def _python_targets(src, content, py_modules):
    found = set()
    pkg = src.rsplit("/", 1)[0].replace("/", ".") if "/" in src else ""
    for from_mod, names, plain in _PY_IMPORT_RE.findall(content):
        candidates = []
        if from_mod:
            if from_mod.startswith("."):
                dots = len(from_mod) - len(from_mod.lstrip("."))
                base = pkg.split(".") if pkg else []
                base = base[: len(base) - (dots - 1)] if dots > 1 else base
                rel = from_mod.lstrip(".")
                candidates.append(".".join(p for p in (*base, rel) if p))
                for name in re.split(r"[,\s()]+", names):
                    if name and name != "*":
                        candidates.append(".".join(p for p in (*base, rel, name) if p))
            else:
                candidates.append(from_mod)
                for name in re.split(r"[,\s()]+", names):
                    if name and name != "*":
                        candidates.append(f"{from_mod}.{name}")
        for mod in (m.strip() for m in plain.split(",")) if plain else []:
            candidates.append(mod.split(" as ")[0].strip())
        for cand in candidates:
            # also match when the repo nests the package under a source root ("src/pkg/mod.py")
            if cand in py_modules:
                found.add(py_modules[cand])
            else:
                for mod, path in py_modules.items():
                    if mod.endswith("." + cand):
                        found.add(path)
                        break
    return found


def _resolve_js(src, spec, paths):
    if not spec.startswith("."):
        return None  # bare specifiers are third-party packages
    base = posixpath.normpath(posixpath.join(posixpath.dirname(src), spec))
    options = [base] + [base + ext for ext in _JS_EXTS] + [f"{base}/index{ext}" for ext in _JS_EXTS]
    return next((o for o in options if o in paths), None)
