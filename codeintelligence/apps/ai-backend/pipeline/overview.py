"""Deterministic (zero-token) repository summary. Stored at ingest time and reused as pre-extracted
context: it answers broad questions ("what is this repo?") and powers the no-quota fallback."""
import json
import os
from collections import Counter

ENTRY_POINTS = (
    "main.py", "app.py", "manage.py", "server.py", "index.js", "index.ts", "server.js", "app.js",
    "main.go", "main.rs", "src/main.rs", "src/index.ts", "src/index.js", "src/main.ts", "app/page.js",
    "app/page.tsx", "pages/index.js", "Program.cs", "Main.java",
)
MANIFESTS = ("package.json", "pyproject.toml", "requirements.txt", "go.mod", "Cargo.toml", "pom.xml", "Gemfile")
LANG = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".java": "Java", ".go": "Go", ".rs": "Rust", ".rb": "Ruby", ".php": "PHP", ".c": "C", ".cpp": "C++",
    ".cs": "C#", ".kt": "Kotlin", ".swift": "Swift", ".html": "HTML", ".css": "CSS", ".sh": "Shell",
    ".ipynb": "Jupyter", ".vue": "Vue", ".dart": "Dart",
}


def build_overview(name: str, url: str, files: list, max_chars: int = 5500) -> str:
    by_path = {f["relative_path"]: f["content"] for f in files}
    langs = Counter(LANG[f["extension"]] for f in files if f["extension"] in LANG)
    parts = [f"Repository: {name} ({url})", f"Indexed files: {len(files)}"]
    if langs:
        parts.append("Languages: " + ", ".join(f"{lang} ({n})" for lang, n in langs.most_common(5)))

    entries = [p for p in by_path if p in ENTRY_POINTS or os.path.basename(p) in ENTRY_POINTS][:6]
    if entries:
        parts.append("Likely entry points: " + ", ".join(entries))

    for path in sorted(by_path, key=lambda p: (p.count("/"), p)):
        if os.path.basename(path) == "package.json":
            try:
                pkg = json.loads(by_path[path])
                deps = list({**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})})[:15]
                parts.append(f"{path}: name={pkg.get('name')}, description={pkg.get('description', '')}, deps={deps}")
            except (ValueError, AttributeError):
                pass
            break
    for manifest in MANIFESTS[1:3]:
        match = next((p for p in sorted(by_path, key=lambda x: x.count("/")) if os.path.basename(p) == manifest), None)
        if match:
            parts.append(f"{match} (head):\n" + "\n".join(by_path[match].splitlines()[:15]))
            break

    readme = next((p for p in sorted(by_path, key=lambda x: x.count("/")) if os.path.basename(p).lower().startswith("readme")), None)
    if readme:
        parts.append(f"{readme} (start):\n{by_path[readme][:1500].strip()}")

    tree = sorted(by_path)
    shown = tree[:70]
    parts.append("File tree:\n" + "\n".join(shown) + (f"\n... and {len(tree) - len(shown)} more" if len(tree) > len(shown) else ""))
    return "\n\n".join(parts)[:max_chars]
