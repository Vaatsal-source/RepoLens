"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import ReactMarkdown from "react-markdown";
import Logo from "../../src/components/Logo";
import JobStatus from "../../src/components/JobStatus";
import { ApiError, deleteRepo, enqueueIngest, getMe, listRepos, streamAnswer } from "../../src/services/codeIntelApi";
import { clearSession, getCachedUser, getToken } from "../../src/lib/session";

const SUGGESTIONS = [
  "What does this project do, in a few sentences?",
  "How is the code organised, and how do the main files depend on each other?",
  "Are there any bugs or risky patterns I should look at first?",
];

const isPending = (repo) => repo.latest_job && ["queued", "running"].includes(repo.latest_job.status);

function suggestName(url) {
  const match = url.trim().match(/github\.com\/[^/]+\/([^/?#]+?)(?:\.git)?\/?$/i);
  return match ? match[1].toLowerCase().replace(/[^a-z0-9_-]/g, "-").slice(0, 40) : "";
}

function useCountdown() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (seconds <= 0) return undefined;
    const t = setTimeout(() => setSeconds((s) => s - 1), 1000);
    return () => clearTimeout(t);
  }, [seconds]);
  return [seconds, setSeconds];
}

export default function Workspace() {
  const router = useRouter();
  const [user, setUser] = useState(null);
  const [repos, setRepos] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [activeId, setActiveId] = useState(null);

  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [ingestError, setIngestError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [ingestWait, setIngestWait] = useCountdown();
  const [confirmDelete, setConfirmDelete] = useState(null);

  const [messages, setMessages] = useState([]);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [askWait, setAskWait] = useCountdown();
  const abortRef = useRef(null);
  const feedRef = useRef(null);

  const handleAuthError = useCallback(
    (err) => {
      if (err instanceof ApiError && err.status === 401) {
        clearSession();
        router.replace("/login");
        return true;
      }
      return false;
    },
    [router],
  );

  const refresh = useCallback(async () => {
    try {
      const list = await listRepos();
      setRepos(list);
      setLoaded(true);
      return list;
    } catch (err) {
      handleAuthError(err);
      return null;
    }
  }, [handleAuthError]);

  // Gate the page and load the user's library.
  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    setUser(getCachedUser());
    getMe().then(setUser).catch(handleAuthError);
    refresh();
  }, [router, refresh, handleAuthError]);

  // While anything is queued or running, poll once per tick for fresh job status.
  const anyPending = repos.some(isPending);
  useEffect(() => {
    if (!anyPending) return undefined;
    const timer = setInterval(refresh, 1500);
    return () => clearInterval(timer);
  }, [anyPending, refresh]);

  // Select a repo automatically: keep the current one, else the newest ready one.
  useEffect(() => {
    if (!repos.length) return;
    if (activeId && repos.some((r) => r.id === activeId)) return;
    const ready = repos.find((r) => r.status === "ready" && r.indexed_at);
    setActiveId(ready ? ready.id : null);
  }, [repos, activeId]);

  useEffect(() => {
    feedRef.current?.scrollTo({ top: feedRef.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  const active = repos.find((r) => r.id === activeId) || null;
  const canAsk = Boolean(active && active.status === "ready" && active.indexed_at);

  function selectRepo(id) {
    if (id === activeId) return;
    abortRef.current?.abort();
    setAsking(false);
    setActiveId(id);
    setMessages([]);
  }

  async function onIngest(event) {
    event.preventDefault();
    setIngestError("");
    setSubmitting(true);
    try {
      const slug = name || suggestName(url);
      await enqueueIngest(url, slug);
      setUrl("");
      setName("");
      setNameTouched(false);
      await refresh();
    } catch (err) {
      if (handleAuthError(err)) return;
      setIngestError(err.message);
      if (err.status === 429 && err.retryAfter) setIngestWait(err.retryAfter);
    } finally {
      setSubmitting(false);
    }
  }

  async function onDelete(id) {
    setConfirmDelete(null);
    try {
      await deleteRepo(id);
      if (id === activeId) {
        setActiveId(null);
        setMessages([]);
      }
      await refresh();
    } catch (err) {
      if (!handleAuthError(err)) setIngestError(err.message);
    }
  }

  async function ask(text) {
    const q = text.trim();
    if (!q || !canAsk || asking || askWait > 0) return;
    setQuestion("");
    setAsking(true);
    const controller = new AbortController();
    abortRef.current = controller;
    setMessages((prev) => [
      ...prev,
      { role: "user", content: q },
      { role: "assistant", content: "", status: "Starting", notices: [], sources: [], error: "" },
    ]);
    const patch = (fn) =>
      setMessages((prev) => {
        const next = [...prev];
        next[next.length - 1] = fn(next[next.length - 1]);
        return next;
      });
    try {
      await streamAnswer(
        q,
        active.id,
        (e) => {
          if (e.type === "status") patch((m) => ({ ...m, status: e.text }));
          else if (e.type === "notice") patch((m) => ({ ...m, notices: m.notices.includes(e.text) ? m.notices : [...m.notices, e.text] }));
          else if (e.type === "sources") patch((m) => ({ ...m, sources: e.files || [], kind: e.query_type }));
          else if (e.type === "token") patch((m) => ({ ...m, content: m.content + e.text }));
          else if (e.type === "error") patch((m) => ({ ...m, error: e.text }));
          else if (e.type === "done") patch((m) => ({ ...m, status: "" }));
        },
        controller.signal,
      );
      patch((m) => ({ ...m, status: "" }));
    } catch (err) {
      if (handleAuthError(err)) return;
      if (err.status === 429 && err.retryAfter) setAskWait(err.retryAfter);
      patch((m) => ({ ...m, status: "", error: err.message }));
    } finally {
      setAsking(false);
    }
  }

  function onLogout() {
    abortRef.current?.abort();
    clearSession();
    router.replace("/");
  }

  const initials = (user?.display_name || "?").split(" ").map((p) => p[0]).slice(0, 2).join("").toUpperCase();

  return (
    <div className="flex h-screen flex-col bg-bg" style={{ backgroundImage: "radial-gradient(60% 40% at 80% 0%, rgba(145,213,255,0.08), transparent 70%)" }}>
      <header className="flex h-16 shrink-0 items-center justify-between border-b border-line px-5">
        <Logo />
        <div className="flex items-center gap-3">
          <div className="hidden text-right sm:block">
            <p className="text-sm font-semibold text-ink">{user?.display_name || " "}</p>
            <p className="text-xs text-dim">{user?.email || " "}</p>
          </div>
          <span className="grid h-9 w-9 place-items-center rounded-full border border-line-strong bg-raised font-display text-sm text-accent" aria-hidden>{initials}</span>
          <button onClick={onLogout} className="rounded-full px-3 py-1.5 text-sm text-soft transition hover:text-ink">Sign out</button>
        </div>
      </header>

      <div className="grid min-h-0 flex-1 grid-rows-[auto_1fr] lg:grid-cols-[360px_1fr] lg:grid-rows-1">
        {/* ---------------- library ---------------- */}
        <aside className="scroll-thin max-h-[42vh] overflow-y-auto border-b border-line p-5 lg:max-h-none lg:border-b-0 lg:border-r">
          <h2 className="font-display text-xl tracking-tight text-ink">Index a repository</h2>
          <form onSubmit={onIngest} className="mt-4 grid gap-3">
            <label className="grid gap-1.5 text-sm text-soft">
              GitHub URL
              <input
                className="field"
                value={url}
                onChange={(e) => {
                  setUrl(e.target.value);
                  if (!nameTouched) setName(suggestName(e.target.value));
                }}
                placeholder="https://github.com/owner/repo"
                inputMode="url"
                autoComplete="off"
              />
            </label>
            <label className="grid gap-1.5 text-sm text-soft">
              Workspace name
              <input
                className="field font-mono"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  setNameTouched(true);
                }}
                placeholder="my-repo"
                maxLength={40}
                autoComplete="off"
              />
            </label>
            <button className="btn btn-primary" disabled={submitting || !url.trim() || !(name || suggestName(url)) || ingestWait > 0}>
              {submitting ? "Queuing…" : ingestWait > 0 ? `Try again in ${ingestWait}s` : "Add to queue"}
            </button>
            <p role="alert" aria-live="polite" className={ingestError ? "text-sm text-danger" : "sr-only"}>{ingestError}</p>
          </form>

          <h2 className="mt-9 font-display text-xl tracking-tight text-ink">Your library</h2>
          {!loaded ? (
            <p className="mt-4 text-sm text-dim">Loading…</p>
          ) : repos.length === 0 ? (
            <p className="mt-4 text-sm leading-relaxed text-dim">Nothing here yet. Add a public GitHub repository above and it will appear with live progress.</p>
          ) : (
            <ul className="mt-4 grid gap-2">
              {repos.map((repo) => {
                const selected = repo.id === activeId;
                return (
                  <li key={repo.id}>
                    <div className={`rounded-2xl border p-3 transition ${selected ? "border-accent/60 bg-accent/[0.06]" : "border-line hover:border-line-strong"}`}>
                      <div className="flex items-start justify-between gap-2">
                        <button onClick={() => selectRepo(repo.id)} disabled={!repo.indexed_at} className="min-w-0 text-left disabled:cursor-default" aria-current={selected}>
                          <span className="block truncate font-mono text-sm text-ink">{repo.id}</span>
                          <span className="block truncate text-xs text-dim">{repo.url.replace("https://github.com/", "").replace(/\.git$/, "")}</span>
                        </button>
                        {confirmDelete === repo.id ? (
                          <span className="flex shrink-0 gap-1 text-xs">
                            <button onClick={() => onDelete(repo.id)} className="rounded px-1.5 py-1 text-danger hover:bg-danger/10">Delete</button>
                            <button onClick={() => setConfirmDelete(null)} className="rounded px-1.5 py-1 text-dim hover:text-ink">Keep</button>
                          </span>
                        ) : (
                          <button onClick={() => setConfirmDelete(repo.id)} disabled={isPending(repo)} className="shrink-0 rounded px-1.5 py-1 text-xs text-dim transition hover:text-danger disabled:opacity-30" aria-label={`Delete ${repo.id}`}>
                            Remove
                          </button>
                        )}
                      </div>
                      <JobStatus repo={repo} />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </aside>

        {/* ---------------- chat ---------------- */}
        <section className="flex min-h-0 flex-col">
          <div className="flex h-14 shrink-0 items-center justify-between border-b border-line px-6">
            <p className="truncate text-sm text-soft">
              {active ? (
                <>Asking about <span className="font-mono text-ink">{active.id}</span></>
              ) : (
                "Select an indexed repository to start"
              )}
            </p>
            {messages.length > 0 && (
              <button onClick={() => setMessages([])} disabled={asking} className="text-sm text-dim transition hover:text-ink disabled:opacity-40">Clear chat</button>
            )}
          </div>

          <div ref={feedRef} className="scroll-thin min-h-0 flex-1 overflow-y-auto px-6 py-6">
            {messages.length === 0 ? (
              <div className="mx-auto flex h-full max-w-xl flex-col justify-center">
                <h1 className="display text-4xl text-ink sm:text-5xl">{canAsk ? "What do you want to know?" : "Add a repo to begin."}</h1>
                <p className="mt-4 text-soft">
                  {canAsk
                    ? "Answers cite the files and line ranges they came from."
                    : "Once a repository finishes indexing it shows up in your library, and you can ask about it here."}
                </p>
                {canAsk && (
                  <ul className="mt-8 grid gap-2">
                    {SUGGESTIONS.map((s) => (
                      <li key={s}>
                        <button onClick={() => ask(s)} className="w-full rounded-2xl border border-line px-4 py-3 text-left text-sm text-soft transition hover:border-accent/60 hover:text-ink">
                          {s}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <div className="mx-auto grid max-w-3xl gap-6">
                {messages.map((m, i) =>
                  m.role === "user" ? (
                    <div key={i} className="max-w-[85%] justify-self-end rounded-2xl rounded-br-md bg-accent/[0.12] px-4 py-3 text-ink">{m.content}</div>
                  ) : (
                    <Answer key={i} message={m} />
                  ),
                )}
              </div>
            )}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              ask(question);
            }}
            className="shrink-0 border-t border-line p-4"
          >
            <div className="mx-auto flex max-w-3xl items-end gap-3">
              <textarea
                className="field max-h-40 min-h-[3rem] resize-none"
                rows={1}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    ask(question);
                  }
                }}
                maxLength={1500}
                disabled={!canAsk}
                placeholder={canAsk ? "Ask about the code…" : "Index a repository first"}
                aria-label="Your question"
              />
              <button className="btn btn-primary shrink-0" disabled={!canAsk || asking || askWait > 0 || !question.trim()}>
                {asking ? "Answering…" : askWait > 0 ? `Wait ${askWait}s` : "Ask"}
              </button>
            </div>
          </form>
        </section>
      </div>
    </div>
  );
}

function Answer({ message }) {
  const waiting = message.status && !message.content;
  return (
    <article className="max-w-[92%]">
      {waiting && (
        <p className="flex items-center gap-2 font-mono text-xs text-dim" role="status">
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
          {message.status}…
        </p>
      )}
      {message.notices.map((n) => (
        <p key={n} className="mb-3 rounded-xl border border-warn/30 bg-warn/[0.06] px-3 py-2 text-sm text-warn">{n}</p>
      ))}
      {message.content && (
        <div className="md">
          <ReactMarkdown>{message.content}</ReactMarkdown>
        </div>
      )}
      {message.error && <p className="mt-2 rounded-xl border border-danger/30 bg-danger/[0.06] px-3 py-2 text-sm text-danger">{message.error}</p>}
      {message.sources?.length > 0 && !message.status && (
        <div className="mt-4">
          <p className="mb-2 text-xs text-dim">Drawn from</p>
          <ul className="flex flex-wrap gap-2">
            {message.sources.map((s, i) => (
              <li key={`${s.file_path}-${s.start_line}-${i}`} className="rounded-full border border-line px-3 py-1 font-mono text-xs text-soft">
                {s.file_path}
                {s.start_line ? `:${s.start_line}-${s.end_line}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}
