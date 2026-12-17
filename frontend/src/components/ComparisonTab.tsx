"use client";

import { useEffect, useMemo, useState } from "react";
import {
  getLeaderboard,
  getLeaderboardCsvUrl,
  getRunAiReviewText,
  getRunAiReviewUrl,
  getRunCsvUrl,
  getRunDetail,
  listRuns,
} from "../lib/api";
import { CATEGORY_KEYS, WINNER_CARDS, categoryLabel } from "../lib/constants";
import { num, percent, timestamp } from "../lib/format";
import type {
  BenchmarkRunSummary,
  LeaderboardResponse,
  ModelProfile,
} from "../lib/types";
import {
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorNote,
  Meter,
  Pill,
  StatusDot,
  focusRing,
} from "./ui";

interface ComparisonTabProps {
  initialRunId?: string;
  onScopeChange: (runId?: string) => void;
  refreshToken: number;
}

type Scope = "global" | "run";

const SYSTEM1_CATEGORY_KEYS = new Set(["system1_noul", "system1_choice", "system1_score"]);
const FIRST_SYSTEM1_KEY = "system1_noul";

function winnerValue(value: number | undefined, unit: string): string {
  if (value === undefined || !Number.isFinite(value)) return "–";
  return unit === "score"
    ? `${num(value, 1)} / 100`
    : unit === "speed"
      ? `${num(value, 1)} tok/s`
      : `${num(value, 0)} MB`;
}

export default function ComparisonTab({
  initialRunId,
  onScopeChange,
  refreshToken,
}: ComparisonTabProps) {
  const [scope, setScope] = useState<Scope>(initialRunId ? "run" : "global");
  const [runId, setRunId] = useState<string | undefined>(initialRunId);
  const [runs, setRuns] = useState<BenchmarkRunSummary[]>([]);
  const [report, setReport] = useState<LeaderboardResponse | undefined>();
  const [error, setError] = useState<string | undefined>();
  const [loading, setLoading] = useState(false);
  const [copyState, setCopyState] = useState<"idle" | "copying" | "copied">("idle");

  useEffect(() => {
    void listRuns()
      .then(setRuns)
      .catch(() => setRuns([]));
  }, [refreshToken]);

  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(async () => {
      setLoading(true);
      setError(undefined);
      try {
        const result =
          scope === "run" && runId
            ? await getRunDetail(runId).then((detail) => detail.report)
            : await getLeaderboard();
        if (!cancelled) setReport(result);
      } catch (err: unknown) {
        if (!cancelled) {
          setReport(undefined);
          setError(err instanceof Error ? err.message : "Unable to load the report.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [scope, runId, refreshToken]);

  const csvUrl = scope === "run" && runId ? getRunCsvUrl(runId) : getLeaderboardCsvUrl();
  const aiReviewRunId = scope === "run" && runId ? runId : runs[0]?.id;

  const handleCopyAiReview = async () => {
    if (!aiReviewRunId) return;
    setCopyState("copying");
    try {
      const text = await getRunAiReviewText(aiReviewRunId);
      await navigator.clipboard.writeText(text);
      setCopyState("copied");
      setTimeout(() => setCopyState("idle"), 2500);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to copy AI review prompt.");
      setCopyState("idle");
    }
  };

  const columnStats = useMemo(() => {
    const profiles = report?.profiles ?? [];
    const categories: Record<string, number> = {};
    const numbers = (values: unknown[]) =>
      values.filter((value): value is number => typeof value === "number" && Number.isFinite(value));
    for (const key of CATEGORY_KEYS) {
      const measured = numbers(profiles.map((profile) => profile.category_scores[key]));
      categories[key] = measured.length ? Math.max(...measured) : 0;
    }
    const speed = Math.max(0, ...numbers(profiles.map((profile) => profile.avg_tokens_per_sec)));
    const latencies = numbers(profiles.map((profile) => profile.avg_ttft_ms)).filter((v) => v > 0);
    const memories = numbers(profiles.map((profile) => profile.peak_vram_mb)).filter((v) => v > 0);
    // Inverted metrics scale against the smallest positive value, so the best
    // (fastest / smallest) result renders as a full bar.
    return {
      categories,
      speed,
      latencyMax: Math.max(0, ...latencies),
      latencyMin: latencies.length ? Math.min(...latencies) : 0,
      memoryMax: Math.max(0, ...memories),
      memoryMin: memories.length ? Math.min(...memories) : 0,
    };
  }, [report]);

  const winnersByModel = useMemo(() => {
    const map: Record<string, string[]> = {};
    for (const card of WINNER_CARDS) {
      const winner = report?.winners[card.key];
      if (winner?.model_id) {
        (map[winner.model_id] ??= []).push(card.title);
      }
    }
    return map;
  }, [report]);

  const setGlobal = () => {
    setScope("global");
    setRunId(undefined);
    onScopeChange(undefined);
  };

  const chooseRun = (value: string) => {
    setScope("run");
    const selected = value || undefined;
    setRunId(selected);
    onScopeChange(selected);
  };

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader
          title="Comparison Scope"
          subtitle="The global leaderboard uses the latest result per model and task; a run scope uses only that run's results."
          action={
            <div className="flex flex-wrap items-center gap-2">
              {aiReviewRunId ? (
                <>
                  <Button
                    size="sm"
                    variant="secondary"
                    busy={copyState === "copying"}
                    onClick={() => void handleCopyAiReview()}
                    title="Copy a complete AI prompt packet (prompts, tool traces, outputs, scores, timings & hardware telemetry) for Gemini or another frontier LLM to audit."
                  >
                    {copyState === "copied" ? "Copied AI Prompt" : "Copy AI Prompt"}
                  </Button>
                  <a
                    href={getRunAiReviewUrl(aiReviewRunId)}
                    download
                    className={`inline-flex items-center justify-center gap-2 rounded-md border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-medium text-accent transition-colors hover:bg-accent/20 ${focusRing}`}
                    title="Download the AI Verification & Recommendation Packet (.md)"
                  >
                    AI Review (.md)
                  </a>
                </>
              ) : null}
              <a
                href={csvUrl}
                download
                className={`inline-flex items-center justify-center gap-2 rounded-md border border-line bg-elevated px-3 py-1.5 text-xs text-ink transition-colors hover:border-accent/60 hover:bg-[#1b2942] ${focusRing}`}
              >
                Export CSV
              </a>
            </div>
          }
        />
        <div className="flex flex-wrap items-center gap-3 px-4 py-3">
          <div className="flex flex-wrap overflow-hidden rounded-md border border-line">
            <button
              type="button"
              onClick={setGlobal}
              aria-pressed={scope === "global"}
              className={`px-3 py-1.5 text-xs font-medium transition-colors ${focusRing} ${
                scope === "global" ? "bg-accent text-canvas" : "bg-elevated text-muted hover:text-ink"
              }`}
            >
              Global Leaderboard (Latest per Model)
            </button>
            <button
              type="button"
              onClick={() => setScope("run")}
              aria-pressed={scope === "run"}
              className={`border-l border-line px-3 py-1.5 text-xs font-medium transition-colors ${focusRing} ${
                scope === "run" ? "bg-accent text-canvas" : "bg-elevated text-muted hover:text-ink"
              }`}
            >
              Historical Run
            </button>
          </div>
          {scope === "run" ? (
            <select
              aria-label="Select a historical run"
              value={runId ?? ""}
              onChange={(event) => chooseRun(event.target.value)}
              className={`max-w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 font-mono text-[11px] text-ink ${focusRing}`}
            >
              <option value="">Select a run…</option>
              {runs.map((run) => (
                <option key={run.id} value={run.id}>
                  {run.session_name || run.id.slice(0, 8)} · {run.status} · {timestamp(run.created_at)}
                </option>
              ))}
            </select>
          ) : null}
          {report ? (
            <span className="ml-auto font-mono text-[11px] text-muted tabular-nums">
              {report.model_count} models · {report.task_count} results · {timestamp(report.generated_at)}
            </span>
          ) : null}
          {loading ? <StatusDot tone="warn" /> : null}
        </div>
        {error ? (
          <div className="px-4 pb-3">
            <ErrorNote message={error} />
          </div>
        ) : null}
      </Card>

      {!report || report.profiles.length === 0 ? (
        <Card>
          <EmptyState
            title="No comparison data yet"
            message="Run the fixed benchmark suite from Benchmark & Models. Results appear here as soon as a run completes."
          />
        </Card>
      ) : (
        <>
          <Card>
            <CardHeader
              title="Category Winners"
              subtitle="Awarded from measured scores, throughput, and peak memory. Empty cards mean the category has no results."
            />
            <ul className="grid grid-cols-1 gap-px bg-line sm:grid-cols-2 lg:grid-cols-3">
              {WINNER_CARDS.map((card) => {
                const winner = report.winners[card.key];
                return (
                  <li key={card.key} className="min-w-0 bg-surface px-4 py-3">
                    <p className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                      {card.title}
                    </p>
                    <p className="mt-2 truncate text-sm font-semibold text-ink" title={winner?.display_name}>
                      {winner?.display_name ?? "Not awarded"}
                    </p>
                    <p className="mt-1 font-mono text-xs tabular-nums text-accent">
                      {winnerValue(winner?.value, card.unit)}
                    </p>
                    <p className="mt-1 text-[10px] leading-relaxed text-muted">{card.caption}</p>
                  </li>
                );
              })}
            </ul>
          </Card>

          <Card>
            <CardHeader
              title="When to Use Each Model"
              subtitle="Advice is derived from each model's per-category scores, pass rate, speed, and measured memory footprint."
            />
            <div className="grid grid-cols-1 gap-px bg-line xl:grid-cols-2">
              {report.profiles.map((profile) => (
                <AdvisorCard
                  key={profile.model_id}
                  profile={profile}
                  tags={winnersByModel[profile.model_id] ?? []}
                />
              ))}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Category Score Matrix & Visual Comparison"
              subtitle="Bars are scaled across the compared models. Latency and memory metrics are inverted so longer bars are always better."
            />
            <p className="mb-2 text-[11px] text-muted md:hidden">
              Swipe sideways to see all comparison columns.
            </p>
            <div
              className="max-w-full overflow-x-auto"
              role="region"
              aria-label="Comparison matrix, horizontally scrollable"
              tabIndex={0}
            >
              <table className="w-full min-w-[1650px] border-collapse text-xs">
                <caption className="sr-only">
                  Category score and performance matrix for all compared models. Higher bars are better.
                </caption>
                <thead>
                  <tr className="bg-elevated/60 text-left">
                    <th scope="col" className="sticky left-0 z-10 bg-elevated px-4 py-2 font-semibold text-muted uppercase">
                      Model
                    </th>
                    {CATEGORY_KEYS.map((key) => (
                      <th
                        key={key}
                        scope="col"
                        className={`min-w-32 px-3 py-2 font-semibold uppercase leading-tight ${
                          SYSTEM1_CATEGORY_KEYS.has(key) ? "text-accent" : "text-muted"
                        } ${key === FIRST_SYSTEM1_KEY ? "border-l border-accent/30" : ""}`}
                        title={
                          SYSTEM1_CATEGORY_KEYS.has(key)
                            ? "Part of the System 1 Decision Suite"
                            : undefined
                        }
                      >
                        {categoryLabel(key)}
                      </th>
                    ))}
                    <th scope="col" className="min-w-28 px-3 py-2 font-semibold text-muted uppercase">
                      Speed tok/s
                    </th>
                    <th scope="col" className="min-w-28 px-3 py-2 font-semibold text-muted uppercase">
                      Latency TTFT
                    </th>
                    <th scope="col" className="min-w-28 px-3 py-2 font-semibold text-muted uppercase">
                      Peak VRAM
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {report.profiles.map((profile) => (
                    <tr key={profile.model_id} className="border-t border-line hover:bg-elevated/30">
                      <th scope="row" className="sticky left-0 z-10 bg-surface px-4 py-2 text-left font-semibold text-ink">
                        <span className="block max-w-52 truncate" title={profile.display_name}>
                          {profile.display_name}
                        </span>
                        <span className="font-mono text-[10px] font-normal text-muted">{profile.provider}</span>
                      </th>
                      {CATEGORY_KEYS.map((key) => {
                        const measured = profile.category_scores[key];
                        const value = typeof measured === "number" && Number.isFinite(measured)
                          ? measured
                          : undefined;
                        return (
                          <td
                            key={key}
                            className={`px-3 py-2 ${key === FIRST_SYSTEM1_KEY ? "border-l border-accent/30" : ""}`}
                          >
                            <ComparisonCell
                              value={value}
                              display={value === undefined ? "–" : num(value, 1)}
                              max={columnStats.categories[key] ?? 0}
                              label={`${categoryLabel(key)} score for ${profile.display_name}`}
                            />
                          </td>
                        );
                      })}
                      <td className="px-3 py-2">
                        <ComparisonCell
                          value={profile.avg_tokens_per_sec}
                          display={num(profile.avg_tokens_per_sec, 1)}
                          max={columnStats.speed}
                          label={`Tokens per second for ${profile.display_name}`}
                        />
                      </td>
                      <td className="px-3 py-2">
                        <ComparisonCell
                          value={profile.avg_ttft_ms}
                          display={profile.avg_ttft_ms > 0 ? `${num(profile.avg_ttft_ms, 0)} ms` : "–"}
                          max={columnStats.latencyMax}
                          min={columnStats.latencyMin}
                          label={`Time to first token for ${profile.display_name}`}
                          invert
                        />
                      </td>
                      <td className="px-3 py-2">
                        <ComparisonCell
                          value={profile.peak_vram_mb}
                          display={profile.peak_vram_mb > 0 ? num(profile.peak_vram_mb, 0) : "–"}
                          max={columnStats.memoryMax}
                          min={columnStats.memoryMin}
                          label={`Peak VRAM for ${profile.display_name}`}
                          invert
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

function ComparisonCell({
  value,
  display,
  max,
  min = 0,
  label,
  invert = false,
}: {
  value?: number;
  display: string;
  max: number;
  min?: number;
  label: string;
  invert?: boolean;
}) {
  const missing = value === undefined || !Number.isFinite(value) || (invert && value <= 0);
  const normalized = missing
    ? 0
    : invert && min > 0
      ? Math.min(100, (min / value) * 100)
      : !invert && max > 0
        ? Math.min(100, (value / max) * 100)
        : 0;
  const tone = missing ? "neutral" : normalized >= 80 ? "good" : normalized >= 50 ? "warn" : "bad";
  return (
    <div>
      <span className={`block font-mono text-[11px] tabular-nums ${missing ? "text-muted" : "text-ink"}`}>
        {display}
      </span>
      <Meter value={normalized} label={label} tone={tone} className="mt-1 h-1" />
    </div>
  );
}

function AdvisorCard({
  profile,
  tags,
}: {
  profile: ModelProfile;
  tags: string[];
}) {
  return (
    <article className="bg-surface px-4 py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold text-ink" title={profile.display_name}>
            {profile.display_name}
          </h3>
          <p className="mt-0.5 truncate font-mono text-[10px] text-muted" title={profile.model_id}>
            {profile.model_id}
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <Pill tone="neutral">{profile.provider}</Pill>
          {tags.map((tag) => (
            <Pill key={tag} tone="good">
              {tag}
            </Pill>
          ))}
        </div>
      </div>

      <div className="mt-3 grid grid-cols-3 gap-3 border-y border-line py-3 sm:grid-cols-6">
        <MetricCell label="Overall" value={`${num(profile.overall_score, 1)} / 100`} tone="good" />
        <MetricCell label="Pass rate" value={percent(profile.pass_rate)} />
        <MetricCell label="Tokens/s" value={num(profile.avg_tokens_per_sec, 1)} />
        <MetricCell label="Avg TTFT" value={`${num(profile.avg_ttft_ms, 0)} ms`} />
        <MetricCell label="Peak VRAM" value={`${num(profile.peak_vram_mb, 0)} MB`} />
        <MetricCell label="Peak RAM" value={`${num(profile.peak_ram_mb, 0)} MB`} />
      </div>

      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <p className="text-[10px] font-semibold tracking-wider text-muted uppercase">Strengths</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {profile.strengths.length ? (
              profile.strengths.map((category) => (
                <Pill key={category} tone="good">{categoryLabel(category)}</Pill>
              ))
            ) : (
              <span className="text-xs text-muted">None measured</span>
            )}
          </div>
        </div>
        <div>
          <p className="text-[10px] font-semibold tracking-wider text-muted uppercase">Weaknesses</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {profile.weaknesses.length ? (
              profile.weaknesses.map((category) => (
                <Pill key={category} tone="bad">{categoryLabel(category)}</Pill>
              ))
            ) : (
              <span className="text-xs text-muted">None measured</span>
            )}
          </div>
        </div>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <p className="text-[10px] font-semibold tracking-wider text-positive uppercase">
            Recommended for
          </p>
          <ul className="mt-1 space-y-1 text-[11px] leading-relaxed text-ink/80">
            {profile.recommended_for.length ? (
              profile.recommended_for.map((item) => <li key={item}>• {item}</li>)
            ) : (
              <li className="text-muted">No measured strength yet.</li>
            )}
          </ul>
        </div>
        <div>
          <p className="text-[10px] font-semibold tracking-wider text-negative uppercase">
            Avoid for
          </p>
          <ul className="mt-1 space-y-1 text-[11px] leading-relaxed text-ink/80">
            {profile.avoid_for.length ? (
              profile.avoid_for.map((item) => <li key={item}>• {item}</li>)
            ) : (
              <li className="text-muted">No measured weakness yet.</li>
            )}
          </ul>
        </div>
      </div>

      <blockquote className="mt-3 rounded-md border border-accent/25 bg-accent/5 px-3 py-2 text-xs leading-relaxed text-ink/90">
        <span className="font-semibold text-accent">Verdict: </span>
        {profile.when_to_use}
      </blockquote>
    </article>
  );
}

function MetricCell({
  label,
  value,
  tone = "neutral",
}: {
  label: string;
  value: string;
  tone?: "good" | "neutral";
}) {
  return (
    <div className="min-w-0">
      <p className="text-[9px] font-semibold tracking-wider text-muted uppercase">{label}</p>
      <p className={`mt-0.5 font-mono text-[11px] font-semibold tabular-nums ${tone === "good" ? "text-positive" : "text-ink"}`}>
        {value}
      </p>
    </div>
  );
}
