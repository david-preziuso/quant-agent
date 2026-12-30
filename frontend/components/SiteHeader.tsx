import Link from "next/link";

export function SiteHeader() {
  return (
    <header className="border-b border-ink-800/90 bg-ink-950/80 backdrop-blur-[2px]">
      <div className="mx-auto flex max-w-workspace flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-4 sm:px-6">
        <Link href="/" className="group ql-focus rounded-sm">
          <div className="font-mono text-[10px] uppercase tracking-[0.22em] text-accent">
            Quant Lab
          </div>
          <div className="text-lg font-semibold tracking-tight text-ink-100 group-hover:text-accent">
            Research Agent
          </div>
        </Link>
        <nav className="flex items-center gap-5 text-sm text-ink-400">
          <Link href="/" className="ql-focus rounded-sm hover:text-ink-100">
            Overview
          </Link>
          <Link href="/history" className="ql-focus rounded-sm hover:text-ink-100">
            Experiments
          </Link>
          <Link href="/scorecard" className="ql-focus rounded-sm hover:text-ink-100">
            Scorecard
          </Link>
          <Link href="/brief" className="ql-focus rounded-sm hover:text-ink-100">
            Latest run
          </Link>
          <span className="hidden font-mono text-[10px] uppercase tracking-[0.12em] text-ink-600 sm:inline">
            research only · no trading
          </span>
        </nav>
      </div>
    </header>
  );
}
