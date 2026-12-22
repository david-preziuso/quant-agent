import { EmptyState } from "@/components/run/EmptyState";
import { fmtPct } from "@/lib/backtestChart";
import { badgeClass } from "@/lib/format";
import type { PaperCall } from "@/lib/types";

const SHOWN = 100;

function Pct({ x }: { x: number | null }) {
  if (x == null) return <span className="text-ink-500">—</span>;
  const tone = x > 0 ? "text-accent" : x < 0 ? "text-red-300" : "text-ink-200";
  return (
    <span className={tone}>
      {x > 0 ? "+" : ""}
      {fmtPct(x)}
    </span>
  );
}

function price(x: number | null): string {
  return x == null ? "—" : `$${x.toFixed(2)}`;
}

function Result({ x }: { x: number | null }) {
  if (x == null) return <span className="text-ink-500">—</span>;
  const [label, tone] = x > 0 ? (["win", "ok"] as const) : x < 0 ? (["loss", "bad"] as const) : (["flat", "neutral"] as const);
  return (
    <span className={`rounded border px-1.5 py-0.5 text-[11px] ${badgeClass(tone)}`}>{label}</span>
  );
}

function bookNote(c: PaperCall): string {
  if (c.in_book) return "traded";
  return c.not_in_book_because ?? (c.live ? "enters next session" : "backfilled");
}

export function CallTable({
  title,
  calls,
  kind,
  empty,
}: {
  title: string;
  calls: PaperCall[];
  kind: "open" | "closed" | "withdrawn";
  empty: string;
}) {
  const heads = [
    "Stock",
    "Called",
    "Entry",
    ...(kind === "closed" ? ["Exit", "Result", "Net return", "Hedged excess"] : []),
    ...(kind === "open" ? ["Return so far"] : []),
    ...(kind === "withdrawn" ? ["Withdrawn", "Return in book"] : []),
    "Recorded",
    "Paper book",
  ];
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="ql-section-label">
          {title} <span className="font-mono">({calls.length})</span>
        </h2>
        {calls.length > SHOWN ? (
          <span className="text-xs text-ink-500">newest {SHOWN} shown; the ledger file has all</span>
        ) : null}
      </div>
      {calls.length === 0 ? (
        <EmptyState title={empty} />
      ) : (
        <div className="overflow-x-auto rounded border border-ink-800">
          <table className="w-full min-w-[860px] text-left text-sm">
            <thead className="bg-ink-900/80 font-mono text-[10px] uppercase tracking-[0.1em] text-ink-500">
              <tr>
                {heads.map((h) => (
                  <th key={h} className="px-3 py-2">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="font-mono text-xs text-ink-300">
              {calls.slice(0, SHOWN).map((c) => (
                <tr key={`${c.rule}-${c.symbol}-${c.signal_date}`} className="border-t border-ink-800 align-top hover:bg-ink-900/50">
                  <td className="px-3 py-2.5">
                    <span className="text-sm text-ink-100">{c.symbol}</span>{" "}
                    <span className="text-ink-500">{c.side.toLowerCase()}</span>
                    <div className="mt-0.5 max-w-[260px] truncate text-[11px] text-ink-500" title={c.rule_title}>
                      {c.rule}
                    </div>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5">{c.signal_date}</td>
                  <td className="whitespace-nowrap px-3 py-2.5">
                    {c.entry_date}
                    <div className="text-ink-500">{price(c.entry_price)}</div>
                  </td>
                  {kind === "closed" ? (
                    <>
                      <td className="whitespace-nowrap px-3 py-2.5">
                        {c.exit_date ?? "—"}
                        <div className="text-ink-500">{price(c.exit_price)}</div>
                      </td>
                      <td className="px-3 py-2.5"><Result x={c.net_return} /></td>
                      <td className="px-3 py-2.5"><Pct x={c.net_return} /></td>
                      <td className="px-3 py-2.5"><Pct x={c.excess_return} /></td>
                    </>
                  ) : null}
                  {kind === "withdrawn" ? (
                    <td className="whitespace-nowrap px-3 py-2.5">{c.withdrawn_at?.slice(0, 10) ?? "—"}</td>
                  ) : null}
                  {kind !== "closed" ? <td className="px-3 py-2.5"><Pct x={c.book_return} /></td> : null}
                  <td className="px-3 py-2.5">
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[11px] ${badgeClass(c.live ? "active" : "warn")}`}
                      title={`Written to the ledger ${c.exported_at}`}
                    >
                      {c.live ? "live" : "backfilled"}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-ink-500">{bookNote(c)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
