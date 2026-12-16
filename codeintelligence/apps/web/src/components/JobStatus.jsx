"use client";

const filesLabel = (n) => `${n} ${n === 1 ? "file" : "files"} indexed`;

const STEPS = [
  { key: "queued", label: "Queued" },
  { key: "cloning", label: "Cloning" },
  { key: "filtering", label: "Filtering" },
  { key: "embedding", label: "Embedding" },
  { key: "indexing", label: "Indexing" },
];

/** Compact indexing indicator shown on each library card: a stage tracker plus a progress bar while embedding. */
export default function JobStatus({ repo }) {
  const job = repo.latest_job;
  if (!job) {
    return repo.indexed_at ? <p className="mt-2 text-xs text-dim">{filesLabel(repo.file_count)}</p> : null;
  }

  if (job.status === "failed") {
    return (
      <div className="mt-3 rounded-xl border border-danger/30 bg-danger/[0.06] px-3 py-2 text-xs leading-relaxed text-danger" role="alert">
        Indexing failed. {job.error || job.message}
        {repo.indexed_at && <span className="block text-soft">The previous index is still available.</span>}
      </div>
    );
  }

  if (job.status === "done") {
    return (
      <p className="mt-2 text-xs text-ok">
        {filesLabel(repo.file_count)}
        {job.message && job.message.startsWith("The embedding quota") ? <span className="mt-1 block text-warn">{job.message}</span> : null}
      </p>
    );
  }

  const current = Math.max(0, STEPS.findIndex((s) => s.key === job.stage));
  const embedding = job.stage === "embedding" && job.progress_total > 0;
  const pct = embedding ? Math.round((job.progress_current / job.progress_total) * 100) : 0;

  return (
    <div className="mt-3" role="status" aria-live="polite">
      <ol className="flex gap-1" aria-label="Indexing progress">
        {STEPS.map((step, i) => (
          <li key={step.key} className="flex-1" aria-current={i === current ? "step" : undefined}>
            <span className={`block h-1 rounded-full ${i < current ? "bg-accent" : i === current ? "animate-pulse bg-accent" : "bg-line-strong/40"}`} />
          </li>
        ))}
      </ol>
      <p className="mt-2 flex items-center justify-between text-xs">
        <span className="text-soft">{job.stage === "queued" ? "Waiting for a free worker" : job.message || STEPS[current].label}</span>
        <span className="font-mono text-dim">{embedding ? `${pct}%` : `${current + 1}/${STEPS.length}`}</span>
      </p>
      {embedding && (
        <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-line-strong/30" aria-hidden>
          <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${pct}%` }} />
        </div>
      )}
    </div>
  );
}
