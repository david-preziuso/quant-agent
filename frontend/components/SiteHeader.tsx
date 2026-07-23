import Link from "next/link";

export function SiteHeader() {
  return (
    <header className="border-b border-ink-800">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-4 sm:px-6">
        <Link href="/" className="group">
          <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-accent">
            Quant Lab
          </div>
          <div className="text-lg font-semibold tracking-tight text-ink-100 group-hover:text-accent">
            AI Research Brief
          </div>
        </Link>
        <nav className="flex items-center gap-4 text-sm text-ink-400">
          <Link href="/" className="hover:text-ink-100">
            Brief
          </Link>
          <span className="hidden font-mono text-[10px] text-ink-600 sm:inline">
            research only · no trading
          </span>
        </nav>
      </div>
    </header>
  );
}
