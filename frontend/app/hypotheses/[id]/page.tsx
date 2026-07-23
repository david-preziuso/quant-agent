import Link from "next/link";
import { notFound } from "next/navigation";
import { ReviewActions } from "@/components/ReviewActions";
import { api, ApiError } from "@/lib/api";
import { formatPct, shortId } from "@/lib/format";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ id: string }>;
}

export default async function HypothesisDetailPage({ params }: PageProps) {
  const { id } = await params;

  let hypothesis;
  try {
    hypothesis = await api.getHypothesis(id);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  return (
    <div className="mx-auto max-w-3xl space-y-8">
      <div className="space-y-3">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Brief
          </Link>
          <span className="mx-2">/</span>
          <span className="font-mono text-ink-400">
            hypotheses/{shortId(id)}
          </span>
        </div>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h1 className="text-2xl font-semibold tracking-tight text-ink-100">
            {hypothesis.title}
          </h1>
          <span className="font-mono text-sm text-accent">
            {formatPct(hypothesis.confidence)} conf
          </span>
        </div>
        <div className="flex flex-wrap gap-3 font-mono text-xs text-ink-400">
          <span>{hypothesis.hypothesis_type}</span>
          <span>hold {hypothesis.holding_period}d</span>
          <span>bench {hypothesis.benchmark}</span>
        </div>
      </div>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Statement
        </h2>
        <p className="text-sm leading-relaxed text-ink-200">
          {hypothesis.hypothesis_statement}
        </p>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Rationale
        </h2>
        <p className="text-sm leading-relaxed text-ink-300">
          {hypothesis.rationale}
        </p>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Expected behavior
        </h2>
        <p className="text-sm leading-relaxed text-ink-300">
          {hypothesis.expected_behavior}
        </p>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Asset universe
        </h2>
        <p className="font-mono text-sm text-ink-200">
          {hypothesis.asset_universe.join(", ")}
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Signal conditions
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[400px] border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
                <th className="py-2 pr-3 font-medium">Feature</th>
                <th className="py-2 pr-3 font-medium">Op</th>
                <th className="py-2 font-medium">Value</th>
              </tr>
            </thead>
            <tbody>
              {hypothesis.signal_conditions.map((c, i) => (
                <tr
                  key={`${c.feature}-${i}`}
                  className="border-b border-ink-800 font-mono text-xs"
                >
                  <td className="py-2 pr-3 text-ink-200">{c.feature}</td>
                  <td className="py-2 pr-3 text-accent">{c.operator}</td>
                  <td className="py-2 text-ink-300">
                    {c.value}
                    {c.value_high != null ? ` … ${c.value_high}` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {hypothesis.source_anomalies.length > 0 ? (
        <section className="space-y-2">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Source anomalies
          </h2>
          <ul className="font-mono text-xs text-ink-400">
            {hypothesis.source_anomalies.map((aid) => (
              <li key={aid}>{aid}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <ReviewActions hypothesisId={hypothesis.hypothesis_id} />
    </div>
  );
}
