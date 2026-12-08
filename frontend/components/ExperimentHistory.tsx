"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { badgeClass, evaluationStatusLabel, formatDateTime, statusTone } from "@/lib/format";
import type { ExperimentHistoryResponse, ExperimentHistoryRow } from "@/lib/types";

const GATE_SHORT: Record<string, string> = {
  SAMPLE_QUALITY: "Sample",
  STATISTICAL_EVIDENCE: "Stats",
  VALIDATION: "Out-of-sample",
  FINAL_HOLDOUT: "Holdout",
  PORTFOLIO_VIABILITY: "Portfolio",
  IMPLEMENTATION_COSTS: "Costs",
  ROBUSTNESS: "Robustness",
  MULTIPLE_TESTING: "Multiple testing",
};

const TYPE_LABEL: Record<string, string> = {
  NEW: "New idea",
  FOLLOW_UP: "Follow-up",
  PREREGISTERED: "Pre-registered",
  RETEST: "Re-test",
};

function pct(x: number | null): string {
  return x == null ? "—" : `${x >= 0 ? "+" : ""}${(x * 100).toFixed(2)}%`;
}

function num(x: number | null, digits = 3): string {
  return x == null ? "—" : x.toFixed(digits);
}

function gateDot(state: string): string {
  switch (state) {
    case "PASS":
      return "bg-accent";
    case "PARTIAL":
      return "bg-amber-400";
    case "FAIL":
      return "bg-red-400";
    default:
      return "bg-ink-600";
  }
}

function GateStrip({ gates }: { gates: ExperimentHistoryRow["gates"] }) {
  if (!gates.length) return <span className="text-ink-600">—</span>;
  return (
    <div className="flex gap-1">
      {gates.map((g) => (
        <span
          key={g.name}
          title={`${GATE_SHORT[g.name] ?? g.name}: ${g.state}`}
          aria-label={`${GATE_SHORT[g.name] ?? g.name}: ${g.state}`}
          className={`h-2.5 w-2.5 rounded-full ${gateDot(g.state)}`}
        />
      ))}
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  return (
    <span
      className={`whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] ${badgeClass(statusTone(status))}`}
    >
      {evaluationStatusLabel(status)}
    </span>
  );
}

interface Group {
  key: string;
  rows: ExperimentHistoryRow[]; // newest first
}

export function ExperimentHistory({ data }: { data: ExperimentHistoryResponse }) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("ALL");
  const [kind, setKind] = useState("ALL");
  const [side, setSide] = useState("ALL");
  const [currentOnly, setCurrentOnly] = useState(false);
  const [open, setOpen] = useState<Record<string, boolean>>({});

  const statuses = Object.keys(data.summary.by_status);
  const current = data.current_methodology_version;

  const groups = useMemo<Group[]>(() => {
    const q = query.trim().toLowerCase();
    const keep = data.experiments.filter(
      (r) =>
        (!q || r.title.toLowerCase().includes(q)) &&
        (status === "ALL" || r.status === status) &&
        (kind === "ALL" || r.research_type === kind) &&
        (side === "ALL" || r.side === side) &&
        (!currentOnly || r.is_current_methodology),
    );
    const byKey = new Map<string, ExperimentHistoryRow[]>();
    for (const r of keep) {
      const list = byKey.get(r.idea_key) ?? [];
      list.push(r);
      byKey.set(r.idea_key, list);
    }
    return [...byKey.entries()].map(([key, rows]) => ({ key, rows }));
  }, [data.experiments, query, status, kind, side, currentOnly]);

  const s = data.summary;
  const tiles = [
    { label: "Experiments", value: s.experiments },
    { label: "Distinct ideas", value: s.ideas },
    { label: "Promising", value: s.by_status.PROMISING ?? 0 },
    { label: `Measured before v${current}`, value: s.stale },
    { label: "Holdouts evaluated", value: s.holdouts_evaluated },
  ];

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {tiles.map((t) => (
          <div key={t.label} className="rounded border border-ink-800 bg-ink-900/60 px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-[0.12em] text-ink-500">
              {t.label}
            </div>
            <div className="text-xl font-semibold text-ink-100">{t.value}</div>
          </div>
        ))}
      </div>

      <div className="text-xs text-ink-500">
        By methodology version:{" "}
        {Object.entries(s.by_methodology_version).map(([v, n], i) => (
          <span key={v} className={Number(v) >= current ? "text-accent" : undefined}>
            {i > 0 ? " · " : ""}v{v}: {n}
          </span>
        ))}
        <span className="ml-2 text-ink-600">
          (re-tested automatically by autopilot, most promising first)
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-sm">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search ideas"
          aria-label="Search ideas"
          className="ql-focus w-56 rounded border border-ink-700 bg-ink-900 px-2 py-1 text-ink-100 placeholder:text-ink-600"
        />
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          aria-label="Filter by status"
          className="ql-focus rounded border border-ink-700 bg-ink-900 px-2 py-1 text-ink-200"
        >
          <option value="ALL">All statuses</option>
          {statuses.map((st) => (
            <option key={st} value={st}>
              {evaluationStatusLabel(st)}
            </option>
          ))}
        </select>
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          aria-label="Filter by kind"
          className="ql-focus rounded border border-ink-700 bg-ink-900 px-2 py-1 text-ink-200"
        >
          <option value="ALL">All kinds</option>
          {Object.entries(TYPE_LABEL).map(([k, label]) => (
            <option key={k} value={k}>
              {label}
            </option>
          ))}
        </select>
        <select
          value={side}
          onChange={(e) => setSide(e.target.value)}
          aria-label="Filter by side"
          className="ql-focus rounded border border-ink-700 bg-ink-900 px-2 py-1 text-ink-200"
        >
          <option value="ALL">Long and short</option>
          <option value="LONG">Long</option>
          <option value="SHORT">Short</option>
        </select>
        <label className="flex items-center gap-2 text-ink-400">
          <input
            type="checkbox"
            checked={currentOnly}
            onChange={(e) => setCurrentOnly(e.target.checked)}
          />
          Current methodology only
        </label>
        <span className="ml-auto flex items-center gap-3 text-xs text-ink-500">
          <span className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-accent" /> pass
          </span>
          <span className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-amber-400" /> partial
          </span>
          <span className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-red-400" /> fail
          </span>
          <span className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-ink-600" /> not tested
          </span>
        </span>
      </div>

      <div className="overflow-x-auto rounded border border-ink-800">
        <table className="w-full min-w-[1100px] text-left text-sm">
          <thead className="bg-ink-900/80 font-mono text-[10px] uppercase tracking-[0.1em] text-ink-500">
            <tr>
              <th className="min-w-[340px] px-3 py-2">Idea</th>
              <th className="px-3 py-2">Verdict</th>
              <th className="px-3 py-2 text-right">Excess / event</th>
              <th className="px-3 py-2 text-right">p</th>
              <th className="px-3 py-2 text-right">Out-of-sample</th>
              <th className="px-3 py-2">Checks</th>
              <th className="px-3 py-2">Holdout</th>
              <th className="px-3 py-2">Method</th>
              <th className="px-3 py-2">Tested</th>
            </tr>
          </thead>
          <tbody>
            {groups.length === 0 ? (
              <tr>
                <td colSpan={9} className="px-3 py-6 text-center text-ink-500">
                  No experiments match these filters.
                </td>
              </tr>
            ) : (
              groups.flatMap((g) => {
                const [latest, ...older] = g.rows;
                const expanded = open[g.key];
                const rows = expanded ? g.rows : [latest];
                return rows.map((r, i) => (
                  <tr
                    key={r.hypothesis_id}
                    className={`border-t border-ink-800/70 align-top ${i > 0 ? "bg-ink-950/60" : ""}`}
                  >
                    <td className="px-3 py-2">
                      <div className={i > 0 ? "pl-4 text-ink-400" : ""}>
                        <Link
                          href={`/hypotheses/${r.hypothesis_id}`}
                          className="ql-focus rounded-sm text-ink-100 hover:text-accent"
                        >
                          {i > 0 ? "↳ " : ""}
                          {r.title}
                        </Link>
                        <div className="mt-0.5 flex flex-wrap gap-2 text-[11px] text-ink-500">
                          <span>{TYPE_LABEL[r.research_type] ?? r.research_type}</span>
                          <span className={r.side === "SHORT" ? "text-amber-300" : undefined}>
                            {r.side.toLowerCase()}
                          </span>
                          {r.holding_period ? <span>{r.holding_period}d hold</span> : null}
                          <span>{r.universe_size} stocks</span>
                          {r.independent_event_count != null ? (
                            <span>{r.independent_event_count.toLocaleString()} indep. events</span>
                          ) : null}
                          {r.preregistration ? <span>prereg: {r.preregistration}</span> : null}
                          {i === 0 && older.length > 0 ? (
                            <button
                              type="button"
                              onClick={() => setOpen({ ...open, [g.key]: !expanded })}
                              className="ql-focus rounded-sm text-accent hover:underline"
                            >
                              {expanded ? "hide" : "show"} {older.length} earlier{" "}
                              {older.length === 1 ? "test" : "tests"}
                            </button>
                          ) : null}
                        </div>
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <StatusBadge status={r.status} />
                      {r.human_review ? (
                        <div className="mt-1 text-[11px] text-ink-500">review: {r.human_review}</div>
                      ) : null}
                    </td>
                    <td
                      className={`px-3 py-2 text-right font-mono ${
                        (r.mean_excess ?? 0) > 0 ? "text-accent" : "text-ink-300"
                      }`}
                    >
                      {pct(r.mean_excess)}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-ink-300">
                      {num(r.pvalue)}
                      {r.bh_adjusted_p != null ? (
                        <div className="text-[10px] text-ink-500">adj {num(r.bh_adjusted_p)}</div>
                      ) : null}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-ink-300">
                      {pct(r.oos_mean_excess)}
                    </td>
                    <td className="px-3 py-2">
                      <GateStrip gates={r.gates} />
                    </td>
                    <td className="px-3 py-2 text-xs text-ink-400">
                      {r.holdout_status === "EVALUATED"
                        ? `evaluated ${pct(r.holdout_mean_excess)}`
                        : r.holdout_status === "UNTOUCHED"
                          ? "untouched"
                          : "—"}
                    </td>
                    <td className="px-3 py-2 text-xs">
                      <span
                        className={`rounded border px-1.5 py-0.5 font-mono ${
                          r.is_current_methodology
                            ? badgeClass("ok")
                            : badgeClass("neutral")
                        }`}
                        title={r.is_current_methodology ? "Current methodology" : "Older methodology"}
                      >
                        v{r.methodology_version}
                      </span>
                      {r.hedge_method ? (
                        <div className="mt-1 text-[11px] text-ink-500">{r.hedge_method} hedge</div>
                      ) : null}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-xs text-ink-500">
                      {formatDateTime(r.created_at)}
                    </td>
                  </tr>
                ));
              })
            )}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-ink-600">
        Research output only, not investment advice. An idea counts as confirmed only after a
        pre-registered final-holdout test.
      </p>
    </div>
  );
}
