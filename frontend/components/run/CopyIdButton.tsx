"use client";

import { useEffect, useState } from "react";

interface CopyIdButtonProps {
  id: string;
  label?: string;
}

export function CopyIdButton({ id, label }: CopyIdButtonProps) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const t = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(t);
  }, [copied]);

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
    } catch {
      /* ignore */
    }
  }

  return (
    <button
      type="button"
      onClick={onCopy}
      className="ql-focus inline-flex items-center gap-1.5 rounded-sm font-mono text-[11px] text-ink-500 transition-colors hover:text-ink-300"
      title="Copy run ID"
    >
      <span>{label ?? id}</span>
      <span className="text-ink-600">{copied ? "copied" : "copy"}</span>
    </button>
  );
}
