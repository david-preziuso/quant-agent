import type { ReactNode } from "react";

/** Minimal renderer for the autopilot digests: headings, bullets, tables,
 *  paragraphs, **bold** and `code`. Builds React elements (no raw HTML). */
function inline(text: string): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={i} className="font-semibold text-ink-100">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return (
        <code key={i} className="font-mono text-[12px] text-ink-300">
          {part.slice(1, -1)}
        </code>
      );
    }
    return part;
  });
}

function cells(line: string): string[] {
  return line.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
}

export function Markdown({ source }: { source: string }) {
  const lines = source.split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    if (line.startsWith("|")) {
      const block: string[] = [];
      while (i < lines.length && lines[i].startsWith("|")) block.push(lines[i++]);
      const [head, ...rest] = block;
      const body = rest.filter((r) => !/^\|\s*-/.test(r));
      out.push(
        <div key={`t${i}`} className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-ink-700 text-ink-400">
                {cells(head).map((c, j) => (
                  <th key={j} className="py-1.5 pr-3 font-medium">
                    {inline(c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.map((r, k) => (
                <tr key={k} className="border-b border-ink-800/70 align-top">
                  {cells(r).map((c, j) => (
                    <td key={j} className="py-1.5 pr-3 text-ink-300">
                      {inline(c)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (line.startsWith("# ")) {
      out.push(
        <h3 key={i} className="text-sm font-semibold text-ink-100">
          {inline(line.slice(2))}
        </h3>,
      );
    } else if (line.startsWith("## ")) {
      out.push(
        <h4 key={i} className="ql-section-label pt-2">
          {inline(line.slice(3))}
        </h4>,
      );
    } else if (line.startsWith("- ")) {
      const items: string[] = [];
      while (i < lines.length && lines[i].startsWith("- ")) items.push(lines[i++].slice(2));
      out.push(
        <ul key={`u${i}`} className="list-disc space-y-1 pl-5 text-sm text-ink-300">
          {items.map((it, k) => (
            <li key={k}>{inline(it)}</li>
          ))}
        </ul>,
      );
      continue;
    } else {
      out.push(
        <p key={i} className="text-sm leading-relaxed text-ink-300">
          {inline(line)}
        </p>,
      );
    }
    i++;
  }
  return <div className="space-y-3">{out}</div>;
}
