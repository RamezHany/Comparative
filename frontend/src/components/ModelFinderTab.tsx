"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  getInstallJob,
  getInstalledFit,
  searchModels,
  startBenchmarkRun,
  startModelInstall,
} from "../lib/api";
import { integer, mbToGb, num } from "../lib/format";
import type {
  FitTier,
  FinderInstallJob,
  FinderSearchResponse,
  InstalledFitResponse,
} from "../lib/types";
import {
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorNote,
  Metric,
  Pill,
  Spinner,
  focusRing,
} from "./ui";

interface ModelFinderTabProps {
  onRunStarted: (runId: string) => void;
  onModelsChanged: () => void;
  refreshToken: number;
}

const USE_CASES = [
  { label: "All", value: "all" },
  { label: "Coding", value: "coding" },
  { label: "SEO & Writing", value: "seo_writing" },
  { label: "Tool Calling", value: "tool_calling" },
  { label: "Lightweight", value: "lightweight" },
] as const;

type UseCaseValue = (typeof USE_CASES)[number]["value"];

const FIT_STYLES: Record<FitTier, string> = {
  full_gpu: "border-positive/40 bg-positive/10 text-positive",
  hybrid_gpu_ram: "border-warning/40 bg-warning/10 text-warning",
  cpu_tight: "border-yellow-300/40 bg-yellow-300/10 text-yellow-200",
  wont_fit: "border-negative/40 bg-negative/10 text-negative",
};

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Request failed.";
}

function formatCount(value: number): string {
  if (!Number.isFinite(value)) return "–";
  if (value >= 1_000_000) return `${num(value / 1_000_000, 1)}M`;
  if (value >= 1000) return `${num(value / 1000, 1)}k`;
  return integer(value);
}

function FitBadge({ tier, label }: { tier: FitTier; label: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ${FIT_STYLES[tier] ?? FIT_STYLES.cpu_tight}`}
    >
      {label}
    </span>
  );
}

export default function ModelFinderTab({
  onRunStarted,
  onModelsChanged,
  refreshToken,
}: ModelFinderTabProps) {
  const [fitData, setFitData] = useState<InstalledFitResponse | undefined>();
  const [fitLoading, setFitLoading] = useState(false);
  const [fitError, setFitError] = useState<string | undefined>();
  const [searchQuery, setSearchQuery] = useState("");
  const [useCase, setUseCase] = useState<UseCaseValue>("all");
  const [searchData, setSearchData] = useState<FinderSearchResponse | undefined>();
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | undefined>();
  const [benchmarkBusy, setBenchmarkBusy] = useState(false);
  const [jobs, setJobs] = useState<Record<string, FinderInstallJob>>({});
  const [copiedRepo, setCopiedRepo] = useState<string | undefined>();
  const [actionNotice, setActionNotice] = useState<string | undefined>();
  const [actionError, setActionError] = useState<string | undefined>();

  const loadFit = useCallback(async () => {
    setFitLoading(true);
    try {
      setFitData(await getInstalledFit());
      setFitError(undefined);
    } catch (error) {
      setFitError(errorMessage(error));
    } finally {
      setFitLoading(false);
    }
  }, []);

  const runSearch = useCallback(async (query: string, selected: UseCaseValue) => {
    setSearchLoading(true);
    try {
      setSearchData(await searchModels(query.trim(), selected));
      setSearchError(undefined);
    } catch (error) {
      setSearchError(errorMessage(error));
    } finally {
      setSearchLoading(false);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(loadFit);
  }, [loadFit, refreshToken]);

  useEffect(() => {
    void Promise.resolve().then(() => runSearch("", "all"));
  }, [runSearch]);

  const pendingSignature = Object.values(jobs)
    .filter((job) => job.status !== "completed" && job.status !== "failed")
    .map((job) => job.job_id)
    .join(",");

  useEffect(() => {
    if (!pendingSignature) return;
    const ids = pendingSignature.split(",");
    let stopped = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    const poll = () => {
      for (const id of ids) {
        void getInstallJob(id)
          .then((job) => {
            if (stopped) return;
            setJobs((previous) => ({ ...previous, [id]: job }));
            if (job.status === "completed" || job.status === "failed") {
              onModelsChanged();
            }
          })
          .catch((error: unknown) => {
            if (stopped) return;
            setJobs((previous) => ({
              ...previous,
              [id]: {
                ...(previous[id] ?? {
                  job_id: id,
                  provider: "lmstudio",
                  target: id,
                  command: "",
                  output_tail: [],
                }),
                status: "failed",
                error: errorMessage(error),
              },
            }));
          });
      }
    };
    const start = () => {
      if (timer !== undefined) clearInterval(timer);
      if (document.hidden) return;
      poll();
      timer = setInterval(poll, 2000);
    };
    const onVisibility = () => {
      if (document.hidden) {
        if (timer !== undefined) clearInterval(timer);
        timer = undefined;
      } else {
        start();
      }
    };
    start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      if (timer !== undefined) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [pendingSignature, onModelsChanged]);

  const jobsByTarget = useMemo(
    () =>
      Object.values(jobs).reduce<Record<string, FinderInstallJob>>(
        (accumulator, job) => {
          accumulator[job.target] = job;
          return accumulator;
        },
        {},
      ),
    [jobs],
  );

  const topFits = useMemo(
    () =>
      (fitData?.recommendations ?? [])
        .filter(
          (item) =>
            item.fit_tier === "full_gpu" || item.fit_tier === "hybrid_gpu_ram",
        )
        .sort((left, right) => right.fit_score - left.fit_score)
        .slice(0, 3),
    [fitData],
  );

  const selectUseCase = (next: UseCaseValue) => {
    setUseCase(next);
    void runSearch(searchQuery, next);
  };

  const benchmarkTopFits = async () => {
    if (topFits.length === 0) return;
    setBenchmarkBusy(true);
    setActionError(undefined);
    setActionNotice(undefined);
    try {
      const created = await startBenchmarkRun({
        mode: "custom",
        model_ids: topFits.map((item) => item.model_id),
        suite_ids: [],
      });
      setActionNotice(
        `Custom run started for ${created.selected_models.length} top-fitting model(s).`,
      );
      onRunStarted(created.id);
    } catch (error) {
      setActionError(errorMessage(error));
    } finally {
      setBenchmarkBusy(false);
    }
  };

  const installModel = async (target: string) => {
    setActionError(undefined);
    setActionNotice(undefined);
    try {
      const job = await startModelInstall({ provider: "lmstudio", target });
      setJobs((previous) => ({ ...previous, [job.job_id]: job }));
      setActionNotice(
        `Install started for ${target}. Job ${job.job_id.slice(0, 8)} is being polled every 2 s.`,
      );
    } catch (error) {
      setActionError(errorMessage(error));
    }
  };

  const copyCommand = async (repoId: string, command: string) => {
    setActionError(undefined);
    try {
      await navigator.clipboard.writeText(command);
      setCopiedRepo(repoId);
    } catch {
      setActionError(
        "Clipboard access was denied. Select the command and copy it manually.",
      );
    }
  };

  const budget = fitData?.budget;
  const recommendations = fitData?.recommendations ?? [];
  const results = searchData?.results ?? [];

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader
          title="Your Hardware Budget"
          subtitle="Memory measured on this host and the largest model size that fits it."
          action={
            <Button size="sm" onClick={() => void loadFit()} busy={fitLoading}>
              Refresh Budget
            </Button>
          }
        />
        {fitError ? (
          <div className="px-4 pt-3">
            <ErrorNote message={`Installed-fit data unavailable: ${fitError}`} />
          </div>
        ) : null}
        <div className="grid grid-cols-1 gap-px bg-line sm:grid-cols-3">
          <div className="bg-surface px-4 py-4">
            <Metric
              label="VRAM"
              value={
                budget
                  ? `${mbToGb(budget.vram_free_mb)} / ${mbToGb(budget.vram_total_mb)}`
                  : "–"
              }
              unit="GB free / total"
            />
          </div>
          <div className="bg-surface px-4 py-4">
            <Metric
              label="Available RAM"
              value={budget ? mbToGb(budget.ram_available_mb) : "–"}
              unit={`GB of ${budget ? mbToGb(budget.ram_total_mb) : "–"} GB`}
            />
          </div>
          <div className="bg-surface px-4 py-4">
            <Metric
              label="Recommended Max Model Size"
              value={budget ? num(budget.recommended_max_model_gb, 1) : "–"}
              unit="GB"
              tone="good"
            />
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Best Installed Models for This Machine"
          subtitle="Ranked by estimated hardware fit. Top fits can be benchmarked in one custom run."
          action={
            <Button
              variant="primary"
              size="sm"
              onClick={() => void benchmarkTopFits()}
              busy={benchmarkBusy}
              disabled={topFits.length === 0 || benchmarkBusy}
            >
              Benchmark Top Fits
            </Button>
          }
        />
        {recommendations.length === 0 ? (
          <EmptyState
            title="No installed-fit estimates yet"
            message={
              fitLoading
                ? "Checking installed models against the current hardware budget…"
                : "Install a model with LM Studio, then refresh to see ranked fits for this machine."
            }
          />
        ) : (
          <ul className="grid grid-cols-1 gap-px bg-line xl:grid-cols-2">
            {recommendations.map((item, index) => (
              <li key={item.model_id} className="bg-surface px-4 py-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[10px] text-muted">
                        #{index + 1}
                      </span>
                      <h3
                        className="truncate text-sm font-semibold text-ink"
                        title={item.display_name}
                      >
                        {item.display_name}
                      </h3>
                      <FitBadge tier={item.fit_tier} label={item.fit_label} />
                      <Pill
                        tone={
                          item.trained_for_tool_use === true
                            ? "good"
                            : item.trained_for_tool_use === false
                              ? "warn"
                              : "neutral"
                        }
                      >
                        {item.trained_for_tool_use === true
                          ? "Tool use ready"
                          : item.trained_for_tool_use === false
                            ? "No tool use declared"
                            : "Tool use unknown"}
                      </Pill>
                    </div>
                    <p
                      className="mt-1 truncate font-mono text-[11px] text-muted"
                      title={item.model_key}
                    >
                      {item.model_key} · {item.provider}
                    </p>
                  </div>
                  <span className="font-mono text-xs font-semibold text-accent">
                    fit score {num(item.fit_score, 0)}
                  </span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <Metric label="Parameters" value={item.params ?? "–"} />
                  <Metric label="Quantization" value={item.quantization ?? "–"} />
                  <Metric label="Size" value={num(item.size_gb, 1)} unit="GB" />
                  <Metric
                    label="Est. VRAM"
                    value={mbToGb(item.estimated_vram_mb)}
                    unit="GB"
                  />
                  <Metric
                    label="Est. total"
                    value={mbToGb(item.estimated_total_mb)}
                    unit="GB"
                  />
                  <Metric
                    label="Context"
                    value={
                      item.max_context_length
                        ? integer(item.max_context_length)
                        : "–"
                    }
                    unit={item.max_context_length ? "tokens" : undefined}
                  />
                  <Metric label="Estimate" value={item.estimate_source} />
                </div>
                <p className="mt-2 text-[11px] leading-relaxed text-muted">
                  {item.reason}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <CardHeader
          title="Discover & Download LM Studio GGUF Models"
          subtitle="Search community GGUF models and install a hardware-sensible quantization with the LM Studio CLI."
          action={
            <span className="font-mono text-[11px] text-muted">
              {results.length} result{results.length === 1 ? "" : "s"}
            </span>
          }
        />
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void runSearch(searchQuery, useCase);
          }}
          className="flex flex-col gap-3 px-4 py-3"
        >
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Search models, e.g. qwen2.5-coder"
              aria-label="Search LM Studio GGUF models"
              className={`min-w-56 flex-1 rounded-md border border-line bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder:text-muted ${focusRing}`}
            />
            <Button type="submit" size="sm" busy={searchLoading}>
              Search Models
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Use case filters">
            {USE_CASES.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={useCase === option.value}
                onClick={() => selectUseCase(option.value)}
                className={`rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors ${focusRing} ${
                  useCase === option.value
                    ? "border-accent bg-accent/15 text-accent"
                    : "border-line bg-elevated/40 text-muted hover:text-ink"
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>
        </form>

        {searchError ? (
          <div className="px-4 pb-3">
            <ErrorNote message={`Model search failed: ${searchError}`} />
          </div>
        ) : null}
        {actionError ? (
          <div className="px-4 pb-3">
            <ErrorNote message={actionError} />
          </div>
        ) : null}
        {actionNotice ? (
          <p role="status" className="px-4 pb-3 text-xs text-positive">
            {actionNotice}
          </p>
        ) : null}

        {results.length === 0 ? (
          <EmptyState
            title="No model results"
            message={
              searchLoading
                ? "Searching community models…"
                : "Try a different query or use-case filter to discover GGUF models."
            }
          />
        ) : (
          <ul className="grid grid-cols-1 gap-px bg-line xl:grid-cols-2">
            {results.map((result) => {
              const job = jobsByTarget[result.repo_id];
              const installRunning = job?.status === "downloading";
              return (
                <li key={result.repo_id} className="bg-surface px-4 py-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3
                          className="truncate text-sm font-semibold text-ink"
                          title={result.repo_id}
                        >
                          {result.model_name}
                        </h3>
                        <FitBadge tier={result.fit_tier} label={result.fit_label} />
                      </div>
                      <p className="mt-1 truncate font-mono text-[11px] text-muted" title={result.repo_id}>
                        {result.repo_id}
                      </p>
                    </div>
                    <span className="font-mono text-xs font-semibold text-accent">
                      fit score {num(result.fit_score, 0)}
                    </span>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <Pill tone="neutral">
                      {formatCount(result.downloads)} downloads
                    </Pill>
                    <Pill tone="neutral">{formatCount(result.likes)} likes</Pill>
                    <Pill tone="good">
                      Quant <span className="font-mono">{result.recommended_quant ?? "–"}</span>
                    </Pill>
                    <Pill tone="neutral">
                      {result.estimated_size_gb !== undefined
                        ? `${num(result.estimated_size_gb, 1)} GB estimated`
                        : "Size unknown"}
                    </Pill>
                    <Pill tone={result.tool_calling_likely ? "good" : "neutral"}>
                      {result.tool_calling_likely
                        ? "Tool calling likely"
                        : "No tool-use signal"}
                    </Pill>
                  </div>
                  {result.tags.length > 0 ? (
                    <p
                      className="mt-2 truncate font-mono text-[10px] text-muted"
                      title={result.tags.join(", ")}
                    >
                      {result.tags.join(" · ")}
                    </p>
                  ) : null}
                  <p className="mt-2 text-[11px] leading-relaxed text-muted">
                    {result.reason}
                  </p>
                  <div className="mt-3 flex items-center gap-2">
                    <input
                      readOnly
                      value={result.lms_install_command}
                      aria-label={`LM Studio install command for ${result.repo_id}`}
                      className={`min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 font-mono text-[10px] text-ink ${focusRing}`}
                    />
                    <Button
                      size="sm"
                      onClick={() =>
                        void copyCommand(result.repo_id, result.lms_install_command)
                      }
                    >
                      {copiedRepo === result.repo_id ? "Copied" : "Copy"}
                    </Button>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <Button
                      size="sm"
                      variant={installRunning ? "secondary" : "primary"}
                      onClick={() => void installModel(result.repo_id)}
                      busy={installRunning}
                      disabled={installRunning}
                    >
                      {job?.status === "completed"
                        ? "Install Again"
                        : "Install via LM Studio"}
                    </Button>
                    {job ? (
                      <span className="inline-flex items-center gap-1.5 font-mono text-[10px] text-muted">
                        {installRunning ? <Spinner /> : null}
                        job {job.job_id.slice(0, 8)} · {job.status}
                        {job.error ? ` · ${job.error}` : ""}
                      </span>
                    ) : null}
                  </div>
                  {job?.output_tail?.length ? (
                    <pre className="mt-2 max-h-24 overflow-auto rounded border border-line bg-canvas px-2 py-1 font-mono text-[10px] leading-relaxed text-ink/80">
                      {job.output_tail.join("\n")}
                    </pre>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}
