"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";

interface DownloadCsvButtonProps {
  runId: string;
  /** Show regenerate control (POST export). */
  allowRegenerate?: boolean;
}

export function DownloadCsvButton({
  runId,
  allowRegenerate = true,
}: DownloadCsvButtonProps) {
  const [busy, setBusy] = useState<"download" | "regenerate" | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function onDownload() {
    setBusy("download");
    setError(null);
    setMessage(null);
    try {
      await api.downloadExport(runId);
      setMessage("Download started");
    } catch (e) {
      setError(
        e instanceof ApiError
          ? e.message
          : e instanceof Error
            ? e.message
            : "Download failed",
      );
    } finally {
      setBusy(null);
    }
  }

  async function onRegenerate() {
    setBusy("regenerate");
    setError(null);
    setMessage(null);
    try {
      const res = await api.regenerateExport(runId);
      if (res.status === "SUCCEEDED") {
        setMessage(`Export ready: ${res.file_name}`);
      } else {
        setError(res.error || `Export status: ${res.status}`);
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
    <div className="flex flex-wrap items-center gap-3">
      <button
        type="button"
        onClick={onDownload}
        disabled={busy != null}
        className="rounded border border-accent/50 bg-accent/10 px-3 py-1.5 text-sm text-accent transition-colors hover:bg-accent/20 disabled:opacity-50"
      >
        {busy === "download" ? "Downloading…" : "Download CSV"}
      </button>
      {allowRegenerate ? (
        <button
          type="button"
          onClick={onRegenerate}
          disabled={busy != null}
          className="rounded border border-ink-600 px-3 py-1.5 text-sm text-ink-300 transition-colors hover:border-ink-500 hover:text-ink-100 disabled:opacity-50"
        >
          {busy === "regenerate" ? "Regenerating…" : "Regenerate CSV"}
        </button>
      ) : null}
      {message ? (
        <span className="font-mono text-xs text-ink-400">{message}</span>
      ) : null}
      {error ? (
        <span className="font-mono text-xs text-red-300">{error}</span>
      ) : null}
    </div>
  );
}
