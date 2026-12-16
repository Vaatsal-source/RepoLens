"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ApiError, login, signup } from "../services/codeIntelApi";
import { getToken, saveSession } from "../lib/session";
import CodeConstellation from "./CodeConstellation";
import Logo from "./Logo";

const COPY = {
  signup: {
    title: "Create your library.",
    sub: "One account keeps every repository you index, ready to question again.",
    cta: "Create account",
    busy: "Creating account…",
    swap: ["Already have an account?", "Sign in", "/login"],
  },
  login: {
    title: "Welcome back.",
    sub: "Pick up where you left off. Your indexed repositories are waiting.",
    cta: "Sign in",
    busy: "Signing in…",
    swap: ["New to RepoLens?", "Create an account", "/signup"],
  },
};

export default function AuthForm({ mode }) {
  const copy = COPY[mode];
  const router = useRouter();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (getToken()) router.replace("/app");
  }, [router]);

  async function onSubmit(event) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const session = mode === "signup" ? await signup(email, password, name) : await login(email, password);
      saveSession(session);
      router.push("/app");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
      setBusy(false);
    }
  }

  return (
    <div className="relative min-h-screen">
      <CodeConstellation fixedStage={0} />
      <header className="relative z-10 mx-auto flex h-20 max-w-6xl items-center px-6">
        <Logo />
      </header>
      <main className="relative z-10 mx-auto flex max-w-6xl justify-center px-6 pb-20 pt-6">
        <div className="w-full max-w-md rounded-3xl border border-line bg-bg/70 p-8 shadow-2xl shadow-black/40 backdrop-blur-xl sm:p-10">
          <h1 className="display text-4xl text-ink">{copy.title}</h1>
          <p className="mt-3 text-soft">{copy.sub}</p>

          <form onSubmit={onSubmit} className="mt-8 grid gap-4" noValidate>
            {mode === "signup" && (
              <label className="grid gap-1.5 text-sm text-soft">
                Your name
                <input className="field" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" required maxLength={60} placeholder="Ada Lovelace" />
              </label>
            )}
            <label className="grid gap-1.5 text-sm text-soft">
              Email
              <input className="field" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required placeholder="you@example.com" />
            </label>
            <label className="grid gap-1.5 text-sm text-soft">
              Password
              <span className="relative block">
                <input
                  className="field pr-16"
                  type={showPassword ? "text" : "password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete={mode === "signup" ? "new-password" : "current-password"}
                  required
                  minLength={8}
                  placeholder={mode === "signup" ? "At least 8 characters" : "Your password"}
                />
                <button type="button" onClick={() => setShowPassword((v) => !v)} className="absolute right-3 top-1/2 -translate-y-1/2 rounded px-1.5 py-1 text-xs text-dim hover:text-ink" aria-pressed={showPassword}>
                  {showPassword ? "Hide" : "Show"}
                </button>
              </span>
            </label>

            <p role="alert" aria-live="polite" className={`min-h-5 text-sm ${error ? "text-danger" : "text-transparent"}`}>{error || "."}</p>

            <button type="submit" disabled={busy || !email || !password || (mode === "signup" && !name)} className="btn btn-primary w-full">
              {busy ? copy.busy : copy.cta}
            </button>
          </form>

          <p className="mt-6 text-center text-sm text-dim">
            {copy.swap[0]}{" "}
            <Link href={copy.swap[2]} className="text-accent underline underline-offset-4">{copy.swap[1]}</Link>
          </p>
        </div>
      </main>
    </div>
  );
}
