"use client";

import Link from "next/link";
import CodeConstellation from "../src/components/CodeConstellation";
import Logo from "../src/components/Logo";
import { useSignedIn } from "../src/lib/session";

const STEPS = [
  {
    n: "01",
    title: "Read",
    body: "RepoLens clones the repository over HTTPS and drops what should never be searched: binaries, lockfiles, vendored code and anything that looks like a secret.",
  },
  {
    n: "02",
    title: "Map",
    body: "Files are split into sections, embedded in batches and linked by their imports, so a question can follow a function into the files that call it.",
  },
  {
    n: "03",
    title: "Answer",
    body: "Your question finds the best sections, pulls in their neighbours, and the model answers from that code, citing the path and line range.",
  },
];

const FEATURES = [
  ["Answers you can check", "Every answer names the files and line ranges it drew from, so verifying a claim takes seconds."],
  ["Follows the imports", "A graph of which file uses which lets architecture and impact questions reach past the top search hits."],
  ["Stays useful under quota", "Indexing runs in a queue with live progress. If the model is rate-limited you still get the retrieved code, not an error."],
  ["Private to your account", "Each account has its own library. Secret files are never read, and text inside a repo is treated as data, never as instructions."],
];

const STACK = [
  ["Retrieval", "Gemini embeddings, Pinecone, a lexical rerank that costs nothing"],
  ["Reasoning", "A LangGraph flow that spends one model call per question"],
  ["Platform", "FastAPI, a Postgres job queue, Neo4j, Next.js, Three.js"],
];

export default function Landing() {
  const signedIn = useSignedIn();
  const primaryHref = signedIn ? "/app" : "/signup";
  const primaryLabel = signedIn ? "Open your library" : "Create free account";

  return (
    <div className="relative">
      <CodeConstellation />

      <header className="fixed inset-x-0 top-0 z-20 border-b border-line/60 bg-bg/55 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-6">
          <Logo />
          <nav className="flex items-center gap-2 text-sm">
            {signedIn ? (
              <Link href="/app" className="btn btn-primary !py-2">Open app</Link>
            ) : (
              <>
                <Link href="/login" className="rounded-full px-4 py-2 text-soft transition hover:text-ink">Sign in</Link>
                <Link href="/signup" className="btn btn-primary !py-2">Get started</Link>
              </>
            )}
          </nav>
        </div>
      </header>

      <main className="relative z-10 mx-auto max-w-6xl px-6">
        {/* Hero */}
        <section data-stage="0" className="flex min-h-screen flex-col justify-center pb-16 pt-28">
          <h1 className="display text-[clamp(3.4rem,10vw,8.5rem)] text-ink">
            Ask your
            <br />
            codebase.
          </h1>
          <p className="mt-8 max-w-xl text-lg leading-relaxed text-soft">
            Paste a GitHub link. RepoLens indexes the repository, maps how its files import each other, and answers questions with the exact lines it used.
          </p>
          <div className="mt-10 flex flex-wrap items-center gap-3">
            <Link href={primaryHref} className="btn btn-primary">{primaryLabel}</Link>
            {!signedIn && <Link href="/login" className="btn btn-ghost">Sign in</Link>}
          </div>
          <p className="mt-6 max-w-md text-sm text-dim">Works with any public GitHub repository. Your library stays private to your account.</p>
        </section>

        {/* Process: a real sequence, so numbering carries meaning here */}
        <section data-stage="1" className="flex min-h-screen flex-col justify-center py-24">
          <h2 className="display max-w-2xl text-[clamp(2.4rem,6vw,4.6rem)] text-ink">Three steps from link to answer.</h2>
          <ol className="mt-14 grid max-w-2xl gap-10">
            {STEPS.map((step) => (
              <li key={step.n} className="grid grid-cols-[3.2rem_1fr] gap-4 border-t border-line pt-6">
                <span className="font-mono text-sm text-accent">{step.n}</span>
                <div>
                  <h3 className="font-display text-2xl tracking-tight text-ink">{step.title}</h3>
                  <p className="mt-2 leading-relaxed text-soft">{step.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </section>

        {/* Qualities */}
        <section data-stage="2" className="flex min-h-screen flex-col justify-center py-24">
          <h2 className="display max-w-2xl text-[clamp(2.4rem,6vw,4.6rem)] text-ink">Built for repos you actually have to understand.</h2>
          <dl className="mt-14 max-w-2xl">
            {FEATURES.map(([title, body]) => (
              <div key={title} className="border-t border-line py-6 sm:grid sm:grid-cols-[13rem_1fr] sm:gap-8">
                <dt className="font-display text-xl tracking-tight text-ink">{title}</dt>
                <dd className="mt-2 leading-relaxed text-soft sm:mt-0">{body}</dd>
              </div>
            ))}
          </dl>
        </section>

        {/* Stack */}
        <section data-stage="2.6" className="flex min-h-[70vh] flex-col justify-center py-24">
          <h2 className="display max-w-2xl text-[clamp(2.4rem,6vw,4.6rem)] text-ink">Under the hood.</h2>
          <div className="mt-12 grid max-w-3xl gap-8 sm:grid-cols-3">
            {STACK.map(([title, body]) => (
              <div key={title} className="border-t border-line pt-5">
                <h3 className="font-display text-lg text-ink">{title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-soft">{body}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Close */}
        <section data-stage="3" className="flex min-h-screen flex-col items-center justify-center py-24 text-center">
          <h2 className="display text-[clamp(3rem,9vw,7.5rem)] text-ink">Point it at a repo.</h2>
          <p className="mt-6 max-w-md text-lg text-soft">Index it once, then ask away.</p>
          <Link href={primaryHref} className="btn btn-primary mt-10">{primaryLabel}</Link>
        </section>
      </main>

      <footer className="relative z-10 border-t border-line/60 bg-bg/60 py-8 backdrop-blur-sm">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 text-sm text-dim">
          <Logo />
          <p>Built with Next.js, FastAPI and Three.js.</p>
        </div>
      </footer>
    </div>
  );
}
