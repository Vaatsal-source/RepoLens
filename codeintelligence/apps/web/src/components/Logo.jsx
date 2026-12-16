import Link from "next/link";

export default function Logo({ href = "/" }) {
  return (
    <Link href={href} className="inline-flex items-center gap-2.5 font-display text-lg font-medium tracking-tight text-ink">
      <svg width="26" height="26" viewBox="0 0 26 26" fill="none" aria-hidden>
        <circle cx="13" cy="13" r="9.5" stroke="var(--accent)" strokeWidth="1.6" />
        <circle cx="13" cy="13" r="3" fill="var(--accent)" />
        <path d="M20 20l4 4" stroke="var(--accent)" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
      RepoLens
    </Link>
  );
}
