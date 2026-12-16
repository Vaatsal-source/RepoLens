"""LangGraph workflow for answering questions about an indexed repository.

    classify -> retrieve -> expand -> (code | architecture | docs | bugs context) -> assemble -> [generate]

Every node before `generate` is free: classification is local, retrieval is one embedding call plus a
vector query, the graph expansion is a Neo4j lookup, and the context builders only format text. The graph
therefore spends exactly one LLM request per question (and zero for repeats, via the answer cache).
Each node degrades instead of failing: no quota -> keyword file matching, no graph -> skip expansion,
no LLM -> extractive answer from the pre-extracted repository overview and retrieved code.
"""
import asyncio
import re
from collections import OrderedDict
from typing import Any, Dict, List, Literal, TypedDict

from langgraph.graph import END, StateGraph

from core import config
from ai import search_engine
from core import services
from ai.gemini_client import LLMUnavailable, QuotaExhausted
from ai.llm import LLM, SYSTEM_PROMPT
from storage.postgres_client import session_scope
from storage.models import FileMetadata, Repository
from ai.search_engine import tokenize


class RepoState(TypedDict, total=False):
    user_query: str
    repository_id: str
    repository_name: str
    repo_url: str
    overview: str
    indexed_at: str
    query_type: Literal["code", "architecture", "documentation", "bug_hunt"]
    chunks: List[Dict[str, Any]]
    neighbors: Dict[str, Any]
    fallback_files: List[str]
    context: str
    focus: str
    prompt: str
    sources: List[Dict[str, Any]]
    notices: List[str]
    answer: str
    degraded: bool
    stream: bool


_ANSWER_CACHE = OrderedDict()  # (repo, indexed_at, question) -> answer text


def _cache_key(state) -> tuple:
    return (state["repository_id"], state.get("indexed_at", ""), re.sub(r"\s+", " ", state["user_query"].lower()).strip())


_TYPE_HINTS = {
    "bug_hunt": ("bug", "issue", "error", "broken", "wrong", "vulnerab", "security", "smell", "dead code", "leak", "race", "fix", "crash", "performance", "slow"),
    "architecture": ("architecture", "structure", "depend", "flow", "diagram", "module", "layer", "imports", "connected", "relationship", "design", "how is", "organized"),
    "documentation": ("what is", "what does this", "readme", "overview", "summary", "summarize", "about", "setup", "install", "run this", "getting started", "explain the repo", "purpose"),
}


def classify_query(query: str) -> str:
    """Keyword intent scoring. Free, instant, and good enough to pick a context template."""
    lowered = query.lower()
    scores = {kind: sum(lowered.count(h) for h in hints) for kind, hints in _TYPE_HINTS.items()}
    best, score = max(scores.items(), key=lambda kv: kv[1])
    return best if score else "code"


def _fence(text: str) -> str:
    return text.replace("</file>", "<\\/file>").replace("</repository>", "<\\/repository>")


def _format_chunks(chunks: list, limit: int) -> str:
    blocks = []
    for c in chunks[:limit]:
        symbols = f' symbols="{c["symbols"]}"' if c.get("symbols") else ""
        blocks.append(
            f'<file path="{c["file_path"]}" lines="{c["start_line"]}-{c["end_line"]}"{symbols}>\n{_fence(c["snippet"])}\n</file>'
        )
    return "\n".join(blocks)


def _format_neighbors(neighbors: dict) -> str:
    lines = []
    for path, info in neighbors.items():
        if info.get("imports"):
            lines.append(f"{path} imports: {', '.join(info['imports'])}")
        if info.get("imported_by"):
            lines.append(f"{path} is imported by: {', '.join(info['imported_by'])}")
    return "\n".join(lines)


class CodeIntelAgenticPlatform:
    def __init__(self, llm: LLM = None):
        self.llm = llm or LLM()
        self.graph = self._compile()

    # ------------------------------------------------------------------ nodes
    def classify(self, state: RepoState):
        return {"query_type": classify_query(state["user_query"]), "notices": []}

    def retrieve(self, state: RepoState):
        notices = list(state.get("notices", []))
        info = self._repo_info(state["repository_id"])
        out = {"repo_url": info["url"], "overview": info["overview"], "indexed_at": info["indexed_at"], "repository_name": info["name"]}
        limit = config.RETRIEVE_TOP_K if state["query_type"] != "bug_hunt" else config.RETRIEVE_TOP_K + 2
        try:
            chunks = search_engine.query_codebase(state["user_query"], state["repository_id"], limit=limit)
        except (QuotaExhausted, LLMUnavailable) as exc:
            print(f"Vector retrieval unavailable: {exc}")
            chunks = []
            notices.append("Semantic search is rate-limited, so I matched files by name instead.")
            out["fallback_files"] = self._keyword_files(state["repository_id"], state["user_query"])
        out["chunks"] = chunks
        out["notices"] = notices
        out["sources"] = [
            {"file_path": c["file_path"], "start_line": c["start_line"], "end_line": c["end_line"], "score": c.get("rank_score")}
            for c in chunks
        ]
        return out

    def expand(self, state: RepoState):
        """One hop over the import graph from the best files: what they use and what uses them."""
        paths = list(dict.fromkeys(c["file_path"] for c in state.get("chunks", [])))[:4]
        try:
            return {"neighbors": services.get("graph").neighbors(state["repository_id"], paths)}
        except Exception as exc:  # noqa: BLE001 - the graph is an enhancement, never a requirement
            print(f"Graph expansion skipped: {exc}")
            return {"neighbors": {}}

    def ctx_code(self, state):
        return self._context(state, n_chunks=config.RETRIEVE_TOP_K, overview=False, neighbors=True,
                             focus="Explain how the relevant code works. Walk through the key functions and how they connect.")

    def ctx_architecture(self, state):
        return self._context(state, n_chunks=4, overview=True, neighbors=True,
                             focus="Describe the structure: main modules, how they depend on each other, and the data flow. Use the import graph.")

    def ctx_docs(self, state):
        return self._context(state, n_chunks=4, overview=True, neighbors=False,
                             focus="Give a clear overview a new contributor could use: purpose, main pieces, and how to run it.")

    def ctx_bugs(self, state):
        return self._context(state, n_chunks=config.RETRIEVE_TOP_K + 2, overview=False, neighbors=True,
                             focus="Review the code for concrete defects: logic errors, unsafe input handling, missing error handling, "
                                   "resource leaks, race conditions. Quote the line range for each finding and say how severe it is. "
                                   "If you find nothing definite, say so instead of speculating.")

    def _context(self, state, *, n_chunks, overview, neighbors, focus):
        parts = []
        if overview or not state.get("chunks"):
            parts.append(f"<overview>\n{_fence(state.get('overview') or 'No overview is available.')}\n</overview>")
        if state.get("chunks"):
            parts.append(f"<files>\n{_format_chunks(state['chunks'], n_chunks)}\n</files>")
        elif state.get("fallback_files"):
            parts.append("<candidate_files>\n" + "\n".join(state["fallback_files"]) + "\n</candidate_files>")
        graph_text = _format_neighbors(state.get("neighbors", {})) if neighbors else ""
        if graph_text:
            parts.append(f"<import_graph>\n{_fence(graph_text)}\n</import_graph>")
        return {"context": "\n".join(parts), "focus": focus}

    def assemble(self, state: RepoState):
        prompt = (
            f'<repository name="{state.get("repository_name", "")}" url="{state.get("repo_url", "")}">\n'
            f"{state['context']}\n</repository>\n\n"
            f"Question: {state['user_query']}\n\nTask: {state['focus']}"
        )
        return {"prompt": prompt}

    def generate(self, state: RepoState):
        key = _cache_key(state)
        if key in _ANSWER_CACHE:
            return {"answer": _ANSWER_CACHE[key], "degraded": False}
        result = self.llm.generate(SYSTEM_PROMPT, state["prompt"], lambda notice: self.extractive_answer(state, notice))
        if not result["degraded"]:
            self._remember(key, result["text"])
        notices = list(state.get("notices", []))
        if result["notice"]:
            notices.append(result["notice"])
        return {"answer": result["text"], "degraded": result["degraded"], "notices": notices}

    # ------------------------------------------------------------------ routing
    @staticmethod
    def _route(state: RepoState) -> str:
        return state["query_type"]

    @staticmethod
    def _after_assemble(state: RepoState) -> str:
        return END if state.get("stream") or not (state.get("chunks") or state.get("overview")) else "generate"

    def _compile(self):
        wf = StateGraph(RepoState)
        for name, fn in [("classify", self.classify), ("retrieve", self.retrieve), ("expand", self.expand),
                         ("ctx_code", self.ctx_code), ("ctx_architecture", self.ctx_architecture),
                         ("ctx_docs", self.ctx_docs), ("ctx_bugs", self.ctx_bugs),
                         ("assemble", self.assemble), ("generate", self.generate)]:
            wf.add_node(name, fn)
        wf.set_entry_point("classify")
        wf.add_edge("classify", "retrieve")
        wf.add_edge("retrieve", "expand")
        wf.add_conditional_edges("expand", self._route, {
            "code": "ctx_code", "architecture": "ctx_architecture", "documentation": "ctx_docs", "bug_hunt": "ctx_bugs"})
        for ctx in ("ctx_code", "ctx_architecture", "ctx_docs", "ctx_bugs"):
            wf.add_edge(ctx, "assemble")
        wf.add_conditional_edges("assemble", self._after_assemble, {"generate": "generate", END: END})
        wf.add_edge("generate", END)
        return wf.compile()

    # ------------------------------------------------------------------ helpers
    def _repo_info(self, repository_id: str) -> dict:
        with session_scope() as session:
            repo = session.get(Repository, repository_id)
            if not repo:
                return {"url": "", "overview": "", "indexed_at": "", "name": ""}
            return {"url": repo.clone_url, "overview": repo.overview or "", "indexed_at": str(repo.indexed_at), "name": repo.name}

    def _keyword_files(self, repository_id: str, query: str) -> list:
        wanted = set(tokenize(query))
        with session_scope() as session:
            paths = [p for (p,) in session.query(FileMetadata.relative_path).filter_by(repository_id=repository_id)]
        scored = sorted(((len(wanted & set(tokenize(p))), p) for p in paths), reverse=True)
        return [p for score, p in scored[:8] if score] or paths[:8]

    @staticmethod
    def _remember(key, text):
        _ANSWER_CACHE[key] = text
        while len(_ANSWER_CACHE) > 128:
            _ANSWER_CACHE.popitem(last=False)

    def extractive_answer(self, state: RepoState, notice: str = None) -> str:
        """No-LLM answer assembled from retrieved code and the stored overview."""
        lines = [f"> {notice}", ""] if notice else []
        if state.get("chunks"):
            lines.append("**Most relevant code I found:**")
            for c in state["chunks"][:4]:
                snippet = c["snippet"].strip().splitlines()
                preview = "\n".join(snippet[:10])
                lines += [f"\n`{c['file_path']}:{c['start_line']}-{c['end_line']}`", f"```\n{preview}\n```"]
        elif state.get("fallback_files"):
            lines.append("**Files that look related:**\n" + "\n".join(f"- `{p}`" for p in state["fallback_files"]))
        if state.get("overview"):
            lines += ["", "**Repository overview:**", state["overview"][:1800]]
        if not state.get("chunks") and not state.get("overview"):
            lines.append("I couldn't find anything relevant to that question in this repository.")
        return "\n".join(lines)

    def _initial(self, query, repository_id, stream):
        return {"user_query": query, "repository_id": repository_id, "stream": stream, "notices": [], "chunks": [], "neighbors": {}}

    # ------------------------------------------------------------------ public API
    def answer(self, query: str, repository_id: str) -> dict:
        state = self.graph.invoke(self._initial(query, repository_id, stream=False))
        if not state.get("answer"):
            state["answer"] = self.extractive_answer(state)
        return {"answer": state["answer"], "sources": state.get("sources", []), "notices": state.get("notices", []), "query_type": state.get("query_type")}

    async def astream(self, query: str, repository_id: str):
        """Yields NDJSON-ready events: status, sources, notice, token, done."""
        status = {
            "classify": "Reading your question",
            "retrieve": "Searching the repository",
            "expand": "Following imports between files",
            "assemble": "Preparing context",
        }
        state = self._initial(query, repository_id, stream=True)
        yield {"type": "status", "text": status["classify"]}
        async for update in self.graph.astream(state, stream_mode="updates"):
            for node, delta in update.items():
                state.update(delta)
                if node in status and node != "classify":
                    yield {"type": "status", "text": status[node]}
        for notice in state.get("notices", []):
            yield {"type": "notice", "text": notice}
        yield {"type": "sources", "files": state.get("sources", []), "query_type": state.get("query_type")}

        key = _cache_key(state)
        if key in _ANSWER_CACHE:
            yield {"type": "notice", "text": "Answered from cache, no model call needed."}
            text = _ANSWER_CACHE[key]
            for i in range(0, len(text), 160):
                yield {"type": "token", "text": text[i : i + 160]}
            yield {"type": "done"}
            return
        if not (state.get("chunks") or state.get("overview")):
            yield {"type": "token", "text": self.extractive_answer(state)}
            yield {"type": "done"}
            return

        yield {"type": "status", "text": "Writing the answer"}
        collected, degraded = [], False
        events = self.llm.stream(SYSTEM_PROMPT, state["prompt"], lambda notice: self.extractive_answer(state, notice))
        sentinel = object()
        while True:
            event = await asyncio.to_thread(next, events, sentinel)
            if event is sentinel:
                break
            kind, value = event
            if kind == "token":
                collected.append(value)
                yield {"type": "token", "text": value}
            elif kind == "notice":
                degraded = True
                yield {"type": "notice", "text": value}
        if collected and not degraded:
            self._remember(key, "".join(collected))
        yield {"type": "done"}
