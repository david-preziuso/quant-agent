"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";

interface ExportButtonsProps {
  runId: string;
  allowRegenerate?: boolean;
}

export function ExportButtons({ runId, allowRegenerate = true }: ExportButtonsProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function download(format: "csv" | "pdf") {
    setBusy(`download-${format}`);
    setError(null);
    setMessage(null);
    try {
      if (format === "pdf") {
        await api.downloadPdfExport(runId);
      } else {
        await api.downloadExport(runId);
      }
      setMessage(`${format.toUpperCase()} download started`);
    } catch (e) {
      const msg =
        e instanceof ApiError
          ? e.message
          : e instanceof Error
            ? e.message
            : "Download failed";
      setError(
        msg.toLowerCase().includes("no ") && msg.toLowerCase().includes("export")
          ? `${format.toUpperCase()} Export Failed — use Retry`
          : msg,
      );
    } finally {
      setBusy(null);
    }
  }

  async function regenerate(format: "csv" | "pdf") {
    setBusy(`regen-${format}`);
    setError(null);
    setMessage(null);
    try {
      const res =
        format === "pdf"
          ? await api.regeneratePdfExport(runId)
          : await api.regenerateExport(runId);
      if (res.status === "SUCCEEDED") {
        setMessage(`${format.toUpperCase()} ready: ${res.file_name}`);
      } else {
        setError(
          res.error ||
            `${format.toUpperCase()} Export Failed — Retry (${res.status})`,
        );
      }
    } catch (e) {
      setError(
        e instanceof ApiError
          ? e.message
          : e instanceof Error
            ? e.message
            : "Regenerate failed",
      );
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={() => download("pdf")}
          disabled={busy != null}
          className="rounded border border-accent/50 bg-accent/10 px-3 py-1.5 text-sm font-medium text-accent transition-colors hover:bg-accent/20 disabled:opacity-50"
        >
          {busy === "download-pdf" ? "Downloading…" : "Download PDF"}
        </button>
        <button
          type="button"
          onClick={() => download("csv")}
          disabled={busy != null}
          className="rounded border border-ink-600 px-3 py-1.5 text-sm text-ink-200 transition-colors hover:border-ink-500 hover:text-ink-100 disabled:opacity-50"
        >
          {busy === "download-csv" ? "Downloading…" : "Download CSV"}
        </button>
        {allowRegenerate ? (
          <>
            <button
              type="button"
              onClick={() => regenerate("pdf")}
              disabled={busy != null}
              className="rounded border border-ink-700 px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-wide text-ink-400 hover:text-ink-200 disabled:opacity-50"
            >
              {busy === "regen-pdf" ? "Retrying…" : "Retry PDF"}
            </button>
            <button
              type="button"
              onClick={() => regenerate("csv")}
              disabled={busy != null}
              className="rounded border border-ink-700 px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-wide text-ink-400 hover:text-ink-200 disabled:opacity-50"
            >
              {busy === "regen-csv" ? "Retrying…" : "Retry CSV"}
            </button>
          </>
        ) : null}
      </div>
      {message ? (
        <span className="font-mono text-xs text-ink-400">{message}</span>
      ) : null}
      {error ? (
        <span className="font-mono text-xs text-red-300">{error}</span>
      ) : null}
    </div>
  );
}
