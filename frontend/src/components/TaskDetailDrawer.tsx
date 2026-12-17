"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { num, parseJson, percent, timestamp, duration } from "../lib/format";
import type { TaskResultRow, ToolCallTrace } from "../lib/types";
import { Button, Pill, focusRing } from "./ui";

interface TaskDetailDrawerProps {
  row?: TaskResultRow;
  onClose: () => void;
}

function BreakdownValue({ value }: { value: unknown }) {
  if (typeof value === "boolean") {
    return <Pill tone={value ? "good" : "bad"}>{value ? "PASS" : "FAIL"}</Pill>;
  }
  if (typeof value === "number") {
    return <span className="font-mono text-[11px] tabular-nums text-ink">{num(value, 2)}</span>;
  }
  if (value === null || value === undefined) {
    return <span className="text-[11px] text-muted">–</span>;
  }
  if (Array.isArray(value)) {
    return (
      <div className="mt-1 flex flex-wrap gap-1.5">
        {value.length ? (
          value.map((item, index) => (
            <span key={index} className="rounded border border-line bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-ink">
              {typeof item === "object" ? JSON.stringify(item) : String(item)}
            </span>
          ))
        ) : (
          <span className="text-[11px] text-muted">empty</span>
        )}
      </div>
    );
  }
  if (typeof value === "object") {
    return (
      <dl className="ml-2 mt-1 space-y-1 border-l border-line pl-3">
        {Object.entries(value).map(([key, nested]) => (
          <div key={key} className="flex flex-wrap items-start gap-2">
            <dt className="min-w-32 font-mono text-[10px] text-muted">{key}</dt>
            <dd className="min-w-0">
              <BreakdownValue value={nested} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  return <span className="text-[11px] text-ink/80">{String(value)}</span>;
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-[9px] font-semibold tracking-wider text-muted uppercase">{label}</dt>
      <dd className="mt-0.5 font-mono text-[11px] tabular-nums text-ink">{value}</dd>
    </div>
  );
}

export default function TaskDetailDrawer({ row, onClose }: TaskDetailDrawerProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  const restoreRef = useRef<HTMLElement | undefined>(undefined);
  const onCloseRef = useRef(onClose);
  const [copiedField, setCopiedField] = useState<string | undefined>();
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!row) return;
    restoreRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    const appRoot = document.getElementById("dashboard-root");
    appRoot?.setAttribute("inert", "");
    closeRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) return;
      const focusables = Array.from(
        dialogRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      );
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (!first || !last) return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      appRoot?.removeAttribute("inert");
      restoreRef.current?.focus();
    };
  }, [row]);

  if (!row) return null;

  const breakdown = parseJson<Record<string, unknown>>(row.score_breakdown_json);
  const trace = parseJson<ToolCallTrace[]>(row.tool_trace_json) ?? [];

  const copyText = (field: string, value: string) => {
    void navigator.clipboard.writeText(value).then(() => {
      setCopiedField(field);
      setTimeout(() => setCopiedField((current) => (current === field ? undefined : current)), 2000);
    });
  };

  const content = (
    <div className="fixed inset-0 z-50 flex justify-end">
      <button
        type="button"
        aria-label="Close task detail"
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-black/70"
      />
      <section
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={`Task detail: ${row.task_title ?? row.task_id}`}
        className="relative flex h-full w-full max-w-2xl flex-col border-l border-line bg-surface shadow-2xl"
      >
        <header className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <p className="font-mono text-[10px] font-semibold tracking-widest text-accent uppercase">
              Task Inspector
            </p>
            <h2 className="mt-1 text-base font-semibold text-ink">
              {row.task_title ?? row.task_id}
            </h2>
            <p className="mt-1 truncate font-mono text-[11px] text-muted" title={row.model_id}>
              {row.model_id} · {row.task_id}
            </p>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close task detail"
            className={`rounded-md border border-line bg-elevated px-2.5 py-1 text-xs text-muted hover:text-ink ${focusRing}`}
          >
            Close
          </button>
        </header>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
          <section>
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={row.passed ? "good" : "bad"}>{row.passed ? "PASSED" : "NOT PASSED"}</Pill>
              <Pill tone="neutral">{row.status}</Pill>
              <span className="font-mono text-lg font-semibold tabular-nums text-ink">
                {num(row.score, 2)} / {num(row.max_score, 0)}
              </span>
            </div>
            {row.error ? (
              <p className="mt-2 rounded border border-negative/40 bg-negative/10 px-3 py-2 text-xs text-negative">
                {row.error}
              </p>
            ) : null}
            <dl className="mt-3 grid grid-cols-2 gap-3 rounded-md border border-line bg-canvas px-3 py-3 sm:grid-cols-4">
              <Detail label="TTFT" value={`${num(row.ttft_ms, 1)} ms`} />
              <Detail label="Duration" value={duration(row.duration_ms)} />
              <Detail label="Load time" value={duration(row.load_time_ms)} />
              <Detail label="Throughput" value={`${num(row.tokens_per_sec, 2)} tok/s`} />
              <Detail label="Prompt tokens" value={String(row.prompt_tokens ?? "–")} />
              <Detail label="Completion tokens" value={String(row.completion_tokens ?? "–")} />
              <Detail label="Total tokens" value={String(row.total_tokens ?? "–")} />
              <Detail label="Peak RAM" value={`${num(row.peak_ram_mb, 0)} MB`} />
              <Detail label="Peak VRAM" value={`${num(row.peak_vram_mb, 0)} MB`} />
              <Detail label="Avg CPU" value={percent(row.avg_cpu_percent)} />
              <Detail label="Avg GPU" value={percent(row.avg_gpu_util_percent)} />
              <Detail label="Recorded" value={timestamp(row.created_at)} />
            </dl>
          </section>

          <section>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
                Task Prompt & Instructions
              </h3>
              {row.user_prompt ? (
                <Button
                  size="sm"
                  onClick={() =>
                    copyText(
                      "prompt",
                      `[SYSTEM PROMPT]\n${row.system_prompt ?? ""}\n\n[USER PROMPT]\n${row.user_prompt ?? ""}`,
                    )
                  }
                >
                  {copiedField === "prompt" ? "Copied Prompt" : "Copy Prompts"}
                </Button>
              ) : null}
            </div>
            {row.system_prompt || row.user_prompt ? (
              <div className="mt-2 space-y-3">
                {row.system_prompt ? (
                  <div>
                    <p className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                      System Prompt
                    </p>
                    <pre className="mt-1 max-h-40 overflow-auto rounded-md border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-ink/85">
                      {row.system_prompt}
                    </pre>
                  </div>
                ) : null}
                {row.user_prompt ? (
                  <div>
                    <p className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                      User Prompt / Task Input
                    </p>
                    <pre className="mt-1 max-h-72 overflow-auto rounded-md border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-ink/85">
                      {row.user_prompt}
                    </pre>
                  </div>
                ) : null}
              </div>
            ) : (
              <p className="mt-2 text-xs text-muted">
                Prompt text is unavailable for this task.
              </p>
            )}
          </section>

          <section>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
                Model Answer (Raw Output)
              </h3>
              {row.raw_output ? (
                <Button size="sm" onClick={() => copyText("answer", row.raw_output ?? "")}>
                  {copiedField === "answer" ? "Copied Answer" : "Copy Answer"}
                </Button>
              ) : null}
            </div>
            <pre className="mt-2 max-h-80 overflow-auto rounded-md border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-ink/85">
              {row.raw_output || "No output was recorded for this task."}
            </pre>
          </section>

          <section>
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Score breakdown criteria
            </h3>
            {breakdown && Object.keys(breakdown).length ? (
              <dl className="mt-2 space-y-2 rounded-md border border-line bg-canvas px-3 py-3">
                {Object.entries(breakdown).map(([key, value]) => (
                  <div key={key} className="flex flex-wrap items-start gap-2 border-b border-line/60 pb-2 last:border-0 last:pb-0">
                    <dt className="min-w-40 font-mono text-[11px] text-muted">{key}</dt>
                    <dd className="min-w-0 flex-1"><BreakdownValue value={value} /></dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="mt-2 text-xs text-muted">No breakdown was recorded for this task.</p>
            )}
          </section>

          <section>
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              MCP / Multi-Tool call trace
            </h3>
            {trace.length ? (
              <ol className="mt-2 space-y-3">
                {trace.map((call, index) => (
                  <li key={index} className="rounded-md border border-line bg-canvas px-3 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Pill tone="neutral">turn {call.turn}</Pill>
                      <span className="font-mono text-[11px] font-semibold text-accent">{call.tool}</span>
                    </div>
                    <div className="mt-2 grid grid-cols-1 gap-2 lg:grid-cols-2">
                      <div className="min-w-0">
                        <p className="text-[9px] font-semibold tracking-wider text-muted uppercase">Arguments</p>
                        <pre className="mt-1 max-h-44 overflow-auto rounded border border-line bg-surface p-2 font-mono text-[10px] leading-relaxed whitespace-pre-wrap text-ink/80">
                          {JSON.stringify(call.arguments ?? {}, null, 2)}
                        </pre>
                      </div>
                      <div className="min-w-0">
                        <p className="text-[9px] font-semibold tracking-wider text-muted uppercase">Result</p>
                        <pre className="mt-1 max-h-44 overflow-auto rounded border border-line bg-surface p-2 font-mono text-[10px] leading-relaxed whitespace-pre-wrap text-ink/80">
                          {JSON.stringify(call.result ?? null, null, 2)}
                        </pre>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="mt-2 text-xs text-muted">
                This task did not require tools, so no call trace was recorded.
              </p>
            )}
          </section>
        </div>

        <footer className="flex justify-end border-t border-line px-5 py-3">
          <Button size="sm" onClick={() => onCloseRef.current()}>Done</Button>
        </footer>
      </section>
    </div>
  );

  if (typeof document === "undefined") return null;
  return createPortal(content, document.body);
}
