import Link from "next/link";

export interface RunTabItem {
  id: string;
  label: string;
  count?: number;
}

interface RunTabsProps {
  runId: string;
  tabs: RunTabItem[];
  activeTab: string;
  outcome?: string;
}

export function RunTabs({ runId, tabs, activeTab, outcome }: RunTabsProps) {
  return (
    <nav
      className="flex gap-1 overflow-x-auto border-b border-ink-800"
      aria-label="Run sections"
    >
      {tabs.map((t) => {
        const selected = activeTab === t.id;
        const href =
          t.id === "hypotheses" && outcome
            ? `/runs/${runId}?tab=${t.id}&outcome=${outcome}`
            : `/runs/${runId}?tab=${t.id}`;
        return (
          <Link
            key={t.id}
            href={href}
            aria-current={selected ? "page" : undefined}
            className={`ql-focus shrink-0 border-b-2 px-3 py-2.5 text-sm transition-colors ${
              selected
                ? "border-accent text-ink-100"
                : "border-transparent text-ink-400 hover:text-ink-200"
            }`}
          >
            {t.label}
            {typeof t.count === "number" ? (
              <span className="ml-1.5 font-mono text-[11px] text-ink-500">
                {t.count}
              </span>
            ) : null}
          </Link>
        );
      })}
    </nav>
  );
}
