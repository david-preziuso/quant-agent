import Link from "next/link";
import { BookChart } from "@/components/scorecard/BookChart";
import { CallTable } from "@/components/scorecard/CallTable";
import { api } from "@/lib/api";
import { fmtPct } from "@/lib/backtestChart";
import { badgeClass, formatDateTime } from "@/lib/format";
import type { PaperRecord, PaperScorecard } from "@/lib/types";

export const dynamic = "force-dynamic";

const VERDICT_TONE = {
  TRACKING: "active",
  PASSED: "ok",
  FAILED: "bad",
  INCONCLUSIVE: "warn",
} as const;

function pct(x: number | null | undefined): string {
  return x == null ? "—" : `${x > 0 ? "+" : ""}${fmtPct(x)}`;
}

function usd(x: number): string {
  return `$${Math.round(x).toLocaleString("en-US")}`;
}

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="ql-surface-subtle px-4 py-3">
      <div className="font-mono text-2xl text-ink-100">{value}</div>
      <div className="mt-1 text-[11px] uppercase tracking-[0.12em] text-ink-500">{label}</div>
      {note ? <div className="mt-1 text-xs text-ink-500">{note}</div> : null}
    </div>
  );
}

function Problem({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded border border-red-900/60 bg-red-950/30 px-4 py-3 text-sm text-red-200">
      {children}
    </div>
  );
}

function Verdicts({ rules }: { rules: PaperScorecard["rules"] }) {
  return (
    <section className="space-y-3">
      <h2 className="ql-section-label">Verdict countdown</h2>
      <ul className="space-y-2">
        {rules.map((r) => (
          <li key={r.name} className="ql-surface-subtle space-y-2 px-4 py-3">
            <div className="flex items-start justify-between gap-3">
              <span className="text-sm text-ink-100">{r.title}</span>
              <span className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[11px] uppercase ${badgeClass(VERDICT_TONE[r.verdict])}`}>
                {r.verdict === "TRACKING" ? `${r.days_to_verdict} days to verdict` : r.verdict.toLowerCase()}
              </span>
            </div>
            <p className="text-xs leading-relaxed text-ink-500">
              {r.verdict_rule} So far: {r.independent_events} non-overlapping events in{" "}
              {r.windows} windows, mean hedged excess{" "}
              {pct(r.mean_excess)}
              {r.pvalue == null ? "" : `, two-sided p ${r.pvalue.toFixed(3)}`}. Interim numbers decide nothing.
            </p>
            {r.spec_edited ? (
              <p className="text-xs text-red-300">This rule was edited after tracking started.</p>
            ) : null}
            {r.spec_removed ? (
              <p className="text-xs text-amber-300">
                This rule&apos;s file was removed. Its record stays here.
              </p>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

function recordNote(r: PaperRecord): string {
  if (!r.closed) return "no live call has closed yet";
  return `mean ${pct(r.mean_net_return)} · best ${pct(r.best)} · worst ${pct(r.worst)}`;
}

function Results({ data }: { data: PaperScorecard }) {
  const p = data.portfolio;
  const r = data.record;
  const late = data.backfilled_record;
  const notTraded = Object.entries(p?.not_traded ?? {});
  return (
    <>
      {p && p.series.length ? (
        <section className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="ql-section-label">Simulated book</h2>
            <span className="font-mono text-[11px] text-ink-500">
              {p.start} to {p.as_of}
            </span>
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat
              label="Paper book"
              value={pct(p.book.total_return)}
              note={`${usd(p.book.value)} · max drawdown ${fmtPct(p.book.max_drawdown)}`}
            />
            <Stat label="SPY, same days" value={pct(p.spy.total_return)} note={`max drawdown ${fmtPct(p.spy.max_drawdown)}`} />
            <Stat label="Random control" value={pct(p.control.total_return)} note={`${p.control.trades} random trades, same days`} />
            <Stat label="Wins · losses" value={`${r.wins} · ${r.losses}`} note={recordNote(r)} />
          </div>
          <BookChart points={p.series} capital={p.rules.starting_capital} />
          <p className="max-w-3xl text-xs leading-relaxed text-ink-500">
            Starts with {usd(p.rules.starting_capital)} on paper. Each live call gets 1/
            {p.rules.max_positions} of the book, at most {p.rules.max_positions} at once, bought at the
            next open and sold when its holding period ends, after costs. Idle cash earns nothing; the
            book was {fmtPct(p.book.average_invested, 0)} invested on average, so it is not a like-for-like
            comparison with SPY. The control copies every trade in a randomly picked stock. It is a single
            draw, so a small gap either way means little.
          </p>
          {notTraded.length ? (
            <p className="text-xs text-ink-500">
              Calls not traded: {notTraded.map(([why, n]) => `${n} ${why}`).join(", ")}.
            </p>
          ) : null}
        </section>
      ) : (
        <p className="ql-surface-subtle px-4 py-4 text-sm leading-relaxed text-ink-400">
          The rules are frozen but tracking has not started, so there is no book yet.
        </p>
      )}

      <CallTable title="Open calls" kind="open" calls={data.open_calls} empty="No open calls." />
      <CallTable title="Closed calls" kind="closed" calls={data.closed_calls} empty="No call has closed yet." />
      {late.closed ? (
        <p className="text-xs text-ink-500">
          {late.closed} backfilled calls ({late.wins} wins, {late.losses} losses) were recorded too late to
          count. They are listed but left out of the win and loss totals and the book.
        </p>
      ) : null}
      {data.withdrawn_calls.length ? (
        <CallTable title="Withdrawn calls" kind="withdrawn" calls={data.withdrawn_calls} empty="" />
      ) : null}
    </>
  );
}

function LedgerNote({ ledger }: { ledger: PaperScorecard["ledger"] }) {
  return (
    <section className="space-y-3">
      <h2 className="ql-section-label">Ledger</h2>
      <div className="ql-surface-subtle space-y-2 px-4 py-3 text-xs leading-relaxed text-ink-400">
        <p>
          <span className={`mr-2 rounded border px-1.5 py-0.5 font-mono text-[11px] ${badgeClass(ledger.ok ? "ok" : "bad")}`}>
            {ledger.ok ? "chain intact" : "chain broken"}
          </span>
          {ledger.entries} entries, {ledger.live_calls} live calls, {ledger.backfilled_calls} backfilled.
          {ledger.not_exported ? ` ${ledger.not_exported} recorded signals are not exported yet.` : ""}
        </p>
        <p>
          Every entry carries the hash of the one before it, so an edited or deleted call breaks the
          chain. Dates are only as good as an independent copy of an earlier hash.
        </p>
        {ledger.head ? <p className="break-all font-mono text-[11px] text-ink-500">head {ledger.head}</p> : null}
      </div>
    </section>
  );
}

export default async function ScorecardPage() {
  let data: PaperScorecard | null = null;
  let error: string | null = null;
  try {
    data = await api.getPaperScorecard();
  } catch (e) {
    error = e instanceof Error ? e.message : "Unable to reach the API. Is the backend running?";
  }

  return (
    <div className="space-y-10">
      <div className="space-y-4">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Overview
          </Link>
          <span className="mx-2 text-ink-700">/</span>
          <span className="font-mono text-ink-400">scorecard</span>
        </div>
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink-100">Paper-trading scorecard</h1>
          <p className="mt-1 max-w-3xl text-sm text-ink-400">
            Every call the research agent has made under rules frozen in advance, win or lose, and what a
            simulated book following them would be worth.
          </p>
        </div>
        <p className="rounded border border-amber-800/50 bg-amber-950/40 px-4 py-3 text-sm text-amber-300">
          {data?.disclaimer ??
            "Paper only. No real money is invested and no orders are placed. Research output, not investment advice."}
        </p>
      </div>

      {error ? <Problem>Could not load the scorecard: {error}</Problem> : null}

      {data ? (
        <>
          {data.error ? <Problem>{data.error}</Problem> : null}
          {data.ledger.problems.length ? (
            <Problem>
              The record does not add up:
              <ul className="mt-1 list-disc pl-5 text-xs">
                {data.ledger.problems.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </Problem>
          ) : null}
          {data.rules.length ? <Verdicts rules={data.rules} /> : null}
          {data.error ? null : data.rules.length === 0 && data.ledger.entries === 0 ? (
            <div className="ql-surface-subtle max-w-3xl space-y-2 px-4 py-6 text-sm leading-relaxed text-ink-400">
              <p className="text-ink-100">No calls yet.</p>
              <p>
                No rule has been enrolled, so there is no track record to show, good or bad. Once a rule is
                frozen, every call is listed here and stays here whatever happens to it. One recorded after its
                entry date is marked as backfilled and does not count.
              </p>
            </div>
          ) : (
            <Results data={data} />
          )}
          <LedgerNote ledger={data.ledger} />
          <p className="font-mono text-[11px] text-ink-600">
            generated {formatDateTime(data.generated_at)} · paper only, not investment advice
          </p>
        </>
      ) : null}
    </div>
  );
}
