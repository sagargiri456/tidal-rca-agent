"use client";

import { useEffect, useRef, useState } from "react";
import { FileCode2, Loader2, ShieldCheck, X } from "lucide-react";
import { getLogFile } from "@/lib/api";
import type { LogFileResponse } from "@/lib/types";

interface LogViewerDrawerProps {
  open: boolean;
  filename: string | null;
  highlightLine: number | null;
  onClose: () => void;
}

export function LogViewerDrawer({
  open,
  filename,
  highlightLine,
  onClose,
}: LogViewerDrawerProps) {
  const [logData, setLogData] = useState<LogFileResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const highlightRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open || !filename) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setLogData(null);

    getLogFile(filename)
      .then((res) => {
        if (!cancelled) setLogData(res);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load log file.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [open, filename]);

  useEffect(() => {
    if (logData && highlightLine && highlightRef.current) {
      highlightRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [logData, highlightLine]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-xs">
      <div className="flex h-full w-full max-w-3xl flex-col border-l border-[#1e293b] bg-[#090d16] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[#1e293b] bg-[#0f1623] px-5 py-3.5">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <FileCode2 className="h-4 w-4 text-sky-400" />
              <h3 className="truncate font-mono text-sm font-semibold text-slate-100">
                {filename}
              </h3>
            </div>
            <p className="mt-0.5 flex items-center gap-1.5 text-[11px] text-emerald-300/90">
              <ShieldCheck className="h-3.5 w-3.5" />
              PII &amp; secrets redacted server-side before delivery
              {highlightLine ? ` • Highlighting line ${highlightLine}` : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-[#334155] p-1.5 text-slate-300 transition hover:bg-slate-800"
            aria-label="Close log viewer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-auto p-3 font-mono text-[11px] leading-5">
          {loading && (
            <div className="flex h-40 items-center justify-center gap-2 text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
              Loading redacted log...
            </div>
          )}
          {error && (
            <div className="rounded-lg border border-red-500/30 bg-red-950/40 p-3 text-red-300">
              {error}
            </div>
          )}
          {!loading && !error && logData && (
            <div className="rounded-xl border border-[#1e293b] bg-[#0b101b]">
              {logData.lines.map((entry) => {
                const isHit = highlightLine === entry.line;
                return (
                  <div
                    key={entry.line}
                    ref={isHit ? highlightRef : null}
                    className={`flex gap-3 px-3 py-0.5 ${
                      isHit
                        ? "border-l-2 border-amber-400 bg-amber-500/15 text-amber-100"
                        : "text-slate-300 hover:bg-slate-900/60"
                    }`}
                  >
                    <span className="w-8 shrink-0 select-none text-right text-slate-600">
                      {entry.line}
                    </span>
                    <span className="whitespace-pre-wrap break-all">{entry.text}</span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
