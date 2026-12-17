"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  getLeaderboard,
  getModels,
  getSuites,
  loadModel,
  startBenchmarkRun,
  unloadModel,
} from "../lib/api";
import { bytesToGb, integer, num } from "../lib/format";
import type {
  BenchmarkSuiteInfo,
  DiscoveredModel,
  ExecutionProvider,
  ModelsResponse,
  ProviderStatus,
  ProviderType,
} from "../lib/types";
import { categoryLabel } from "../lib/constants";
import {
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorNote,
  Pill,
  Spinner,
  StatusDot,
  focusRing,
} from "./ui";

interface ModelsTabProps {
  onRunStarted: (runId: string) => void;
  onModelsChanged?: () => void;
  refreshToken: number;
}

type ProviderFilter = "all" | ProviderType;

const PROVIDER_LIST: ProviderType[] = ["ollama", "lmstudio", "unsloth"];

const PROVIDER_LABELS: Record<ProviderType, string> = {
  ollama: "Ollama",
  lmstudio: "LM Studio",
  unsloth: "Unsloth Studio",
};

const SYSTEM1_CAPABILITY = "decision";
const SYSTEM1_BADGE_TITLE =
  "System 1 decision models automatically run the System 1 Decision Suite (Noul / Choice / Score) in Full Benchmark mode.";

function isSystem1Model(model: DiscoveredModel): boolean {
  return model.capabilities.includes(SYSTEM1_CAPABILITY);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Request failed.";
}

function selectedTaskCount(
  suite: BenchmarkSuiteInfo,
  selectedTasks: Set<string>,
): number {
  return suite.tasks.filter((task) => selectedTasks.has(task.id)).length;
}

function isSuiteFullySelected(
  suite: BenchmarkSuiteInfo,
  selectedTasks: Set<string>,
): boolean {
  return (
    suite.tasks.length > 0 &&
    selectedTaskCount(suite, selectedTasks) === suite.tasks.length
  );
}

export default function ModelsTab({
  onRunStarted,
  onModelsChanged,
  refreshToken,
}: ModelsTabProps) {
  const [data, setData] = useState<ModelsResponse | undefined>();
  const [suites, setSuites] = useState<BenchmarkSuiteInfo[]>([]);
  const [testedIds, setTestedIds] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState("");
  const [providerFilter, setProviderFilter] = useState<ProviderFilter>("all");
  const [system1Only, setSystem1Only] = useState(false);
  const [includeEmbeddings, setIncludeEmbeddings] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [selectedTasks, setSelectedTasks] = useState<Set<string>>(new Set());
  const [executionProvider, setExecutionProvider] = useState<ExecutionProvider>("native");
  const [sessionName, setSessionName] = useState("");
  const [busy, setBusy] = useState(false);
  const [refreshingModels, setRefreshingModels] = useState(false);
  const [modelAction, setModelAction] = useState<string | undefined>();
  const [error, setError] = useState<string | undefined>();
  const [notice, setNotice] = useState<string | undefined>();

  const loadModels = useCallback(
    async (refresh: boolean) => {
      if (refresh) setRefreshingModels(true);
      try {
        const response = await getModels(refresh, includeEmbeddings);
        setData(response);
        setError(undefined);
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        if (refresh) setRefreshingModels(false);
      }
    },
    [includeEmbeddings],
  );

  useEffect(() => {
    void Promise.resolve().then(() => loadModels(false));
  }, [loadModels, refreshToken]);

  useEffect(() => {
    void getSuites()
      .then((response) => {
        setSuites(response.suites);
        setSelectedTasks(
          new Set(
            response.suites.flatMap((suite) => suite.tasks.map((task) => task.id)),
          ),
        );
      })
      .catch(() => setSuites([]));
    void getLeaderboard()
      .then((report) =>
        setTestedIds(new Set(report.profiles.map((profile) => profile.model_id))),
      )
      .catch(() => setTestedIds(new Set()));
  }, []);

  const llmModels = useMemo(
    () => (data?.models ?? []).filter((model) => model.model_type === "llm"),
    [data],
  );

  const visibleModels = useMemo(() => {
    const query = search.trim().toLowerCase();
    return llmModels.filter((model) => {
      if (providerFilter !== "all" && model.provider !== providerFilter) return false;
      if (system1Only && !isSystem1Model(model)) return false;
      if (!query) return true;
      return [model.display_name, model.model_key, model.id, model.architecture ?? ""]
        .join(" ")
        .toLowerCase()
        .includes(query);
    });
  }, [llmModels, providerFilter, search, system1Only]);

  const toggleSelected = (id: string) => {
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleTask = (id: string) => {
    setSelectedTasks((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSuiteTasks = (suite: BenchmarkSuiteInfo) => {
    setSelectedTasks((previous) => {
      const next = new Set(previous);
      const removeAll = isSuiteFullySelected(suite, previous);
      for (const task of suite.tasks) {
        if (removeAll) next.delete(task.id);
        else next.add(task.id);
      }
      return next;
    });
  };

  const handleModelAction = async (model: DiscoveredModel, action: "load" | "unload") => {
    setModelAction(`${model.id}:${action}`);
    setError(undefined);
    setNotice(undefined);
    try {
      const result =
        action === "load"
          ? await loadModel({ provider: model.provider, model_key: model.model_key })
          : await unloadModel({ provider: model.provider, model_key: model.model_key });
      if (!result.success) {
        setError(result.error ?? `${action} failed for ${model.display_name}.`);
      } else {
        setNotice(
          action === "load"
            ? `${model.display_name} loaded in ${num(result.load_time_ms, 0)} ms.`
            : `${model.display_name} unloaded. Memory is ${result.lifecycle.clean ? "clean" : "still occupied"}.`,
        );
      }
      await loadModels(false);
      onModelsChanged?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setModelAction(undefined);
    }
  };

  const run = async (mode: "full" | "custom") => {
    if (mode === "custom" && selected.size === 0) {
      setError("Select at least one model before running a custom benchmark.");
      return;
    }
    if (mode === "custom" && selectedTasks.size === 0) {
      setError("Select at least one task before running a custom benchmark.");
      return;
    }
    setBusy(true);
    setError(undefined);
    setNotice(undefined);
    try {
      const fullSuites = suites
        .filter((suite) => isSuiteFullySelected(suite, selectedTasks))
        .map((suite) => suite.id);
      const created = await startBenchmarkRun({
        mode,
        model_ids: mode === "custom" ? [...selected] : [],
        suite_ids: mode === "custom" ? fullSuites : [],
        task_ids: mode === "custom" ? [...selectedTasks] : [],
        execution_provider: executionProvider,
        session_name: sessionName.trim() || undefined,
      });
      setNotice(
        `Run ${created.id.slice(0, 8)} started for ${created.selected_models.length} model(s).`,
      );
      onRunStarted(created.id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const providers: Record<ProviderType, ProviderStatus | undefined> = {
    ollama: data?.providers.ollama,
    lmstudio: data?.providers.lmstudio,
    unsloth: data?.providers.unsloth,
  };

  const taskCount = suites.reduce((total, suite) => total + suite.task_count, 0);
  const taskIds = useMemo(
    () => suites.flatMap((suite) => suite.tasks.map((task) => task.id)),
    [suites],
  );
  const fullSuiteCount = suites.filter((suite) =>
    isSuiteFullySelected(suite, selectedTasks),
  ).length;

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader
          title="Providers & Discovery"
          subtitle="Models are discovered live from Ollama, LM Studio, and Unsloth Studio. Nothing is hardcoded."
          action={
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-muted">
                <input
                  type="checkbox"
                  checked={includeEmbeddings}
                  onChange={(event) => setIncludeEmbeddings(event.target.checked)}
                  className={`size-3.5 accent-sky-400 ${focusRing}`}
                />
                Include embeddings
              </label>
              <Button
                size="sm"
                onClick={() => void loadModels(true)}
                busy={refreshingModels}
              >
                Refresh Models
              </Button>
            </div>
          }
        />
        <div className="flex flex-wrap items-center gap-2 px-4 py-3">
          {PROVIDER_LIST.map((provider) => {
            const status = providers[provider];
            return (
              <Pill
                key={provider}
                tone={status?.reachable ? "good" : "bad"}
                title={
                  status?.limited
                    ? "Limited metadata: LM Studio CLI unavailable"
                    : (status?.error ?? status?.source ?? "No status reported")
                }
              >
                <StatusDot tone={status?.reachable ? "good" : "bad"} />
                {PROVIDER_LABELS[provider]}:
                <span className="font-mono">
                  {status?.reachable ? `${status.model_count} models` : "unreachable"}
                </span>
                {status?.limited ? (
                  <span className="font-mono text-accent"> limited</span>
                ) : null}
              </Pill>
            );
          })}
          <span className="font-mono text-[11px] text-muted">
            Discovered LLM models: {llmModels.length}
          </span>
        </div>
        {PROVIDER_LIST.some(
          (provider) => !providers[provider]?.reachable && providers[provider]?.error,
        ) ? (
          <ul className="space-y-1 px-4 pb-3 text-[11px] leading-relaxed text-negative">
            {PROVIDER_LIST.map((provider) => {
              const status = providers[provider];
              if (status?.reachable || !status?.error) return null;
              return (
                <li key={provider}>
                  {PROVIDER_LABELS[provider]}: {status.error}
                </li>
              );
            })}
          </ul>
        ) : null}
        {modelAction ? (
          <div
            role="status"
            aria-live="polite"
            className="mx-4 mb-3 flex items-center gap-2 rounded-md border border-accent/40 bg-accent/10 px-3 py-2 text-xs text-ink"
          >
            <Spinner />
            <span>
              {modelAction.endsWith(":load")
                ? `Loading ${llmModels.find((m) => `${m.id}:load` === modelAction)?.display_name ?? "model"} into inference memory…`
                : `Unloading ${llmModels.find((m) => `${m.id}:unload` === modelAction)?.display_name ?? "model"} and verifying clean memory…`}
            </span>
          </div>
        ) : null}
        {error ? (
          <div className="px-4 pb-3">
            <ErrorNote message={error} />
          </div>
        ) : null}
        {notice ? (
          <p role="status" className="px-4 pb-3 text-xs text-positive">
            {notice}
          </p>
        ) : null}
      </Card>

      <Card>
        <CardHeader
          title="Discovered Models"
          subtitle="Only one model may be resident in inference memory at a time. Loading a model releases all others first."
          action={
            <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
              <input
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search models…"
                aria-label="Search models"
                className={`w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder:text-muted sm:w-44 ${focusRing}`}
              />
              <div className="flex flex-wrap overflow-hidden rounded-md border border-line">
                {(["all", ...PROVIDER_LIST] as ProviderFilter[]).map((filter) => (
                  <button
                    key={filter}
                    type="button"
                    onClick={() => setProviderFilter(filter)}
                    aria-pressed={providerFilter === filter}
                    className={`px-2.5 py-1.5 text-[11px] font-medium transition-colors ${focusRing} ${
                      providerFilter === filter
                        ? "bg-accent text-canvas"
                        : "bg-elevated text-muted hover:text-ink"
                    }`}
                  >
                    {filter === "all" ? "All" : PROVIDER_LABELS[filter]}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => setSystem1Only((previous) => !previous)}
                aria-pressed={system1Only}
                title={SYSTEM1_BADGE_TITLE}
                className={`rounded-md border px-2.5 py-1.5 text-[11px] font-medium transition-colors ${focusRing} ${
                  system1Only
                    ? "border-positive/40 bg-positive/10 text-positive"
                    : "border-line bg-elevated text-muted hover:text-ink"
                }`}
              >
                System 1 only
              </button>
            </div>
          }
        />
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
          <Button
            size="sm"
            onClick={() => setSelected(new Set(visibleModels.map((model) => model.id)))}
          >
            Select All Models
          </Button>
          <Button
            size="sm"
            onClick={() =>
              setSelected(
                new Set(
                  llmModels
                    .filter((model) => !testedIds.has(model.id))
                    .map((model) => model.id),
                ),
              )
            }
          >
            Untested Only
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>
            Clear
          </Button>
          <span className="ml-auto font-mono text-[11px] text-muted">
            {selected.size} selected · {visibleModels.length} shown
          </span>
        </div>

        {!data ? (
          <div
            role="status"
            className="flex items-center justify-center gap-2.5 px-6 py-12 text-xs text-muted"
          >
            <Spinner />
            <span>Discovering live models from Ollama, LM Studio, and Unsloth Studio…</span>
          </div>
        ) : visibleModels.length === 0 ? (
          <EmptyState
            title="No models available"
            message="No discovered LLM models match the current filters. Refresh discovery after downloading a model."
          />
        ) : (
          <ul className="grid grid-cols-1 gap-px bg-line lg:grid-cols-2 2xl:grid-cols-3">
            {visibleModels.map((model) => {
              const isSelected = selected.has(model.id);
              const loadingThis = modelAction === `${model.id}:load`;
              const unloadingThis = modelAction === `${model.id}:unload`;
              const busyThis = loadingThis || unloadingThis;
              return (
                <li
                  key={model.id}
                  className={`px-4 py-3 transition-colors ${
                    busyThis ? "bg-accent/5 ring-1 ring-inset ring-accent/40" : "bg-surface"
                  }`}
                >
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleSelected(model.id)}
                      aria-label={`Select ${model.display_name} for benchmarking`}
                      className={`mt-1 size-4 shrink-0 accent-sky-400 ${focusRing}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="truncate text-sm font-semibold text-ink" title={model.display_name}>
                          {model.display_name}
                        </h3>
                        <Pill tone={model.provider === "ollama" ? "good" : model.provider === "unsloth" ? "warn" : "neutral"}>
                          {PROVIDER_LABELS[model.provider]}
                        </Pill>
                        {isSystem1Model(model) ? (
                          <Pill tone="good" title={SYSTEM1_BADGE_TITLE}>
                            System 1 · Decision
                          </Pill>
                        ) : null}
                        {loadingThis ? (
                          <Pill tone="warn">
                            <Spinner />
                            Loading…
                          </Pill>
                        ) : unloadingThis ? (
                          <Pill tone="warn">
                            <Spinner />
                            Unloading…
                          </Pill>
                        ) : model.is_loaded ? (
                          <Pill tone="warn">Loaded</Pill>
                        ) : null}
                      </div>
                      <p className="mt-1 truncate font-mono text-[11px] text-muted" title={model.model_key}>
                        {model.model_key}
                      </p>
                      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px] sm:grid-cols-3">
                        <Spec label="Parameters" value={model.params} />
                        <Spec label="Quantization" value={model.quantization} />
                        <Spec label="Architecture" value={model.architecture} />
                        <Spec label="Size" value={`${bytesToGb(model.size_bytes)} GB`} />
                        <Spec
                          label="Context"
                          value={
                            model.max_context_length
                              ? `${integer(model.max_context_length)} tokens`
                              : undefined
                          }
                        />
                        <Spec
                          label="Tool use"
                          value={
                            model.trained_for_tool_use === undefined
                              ? "Unknown"
                              : model.trained_for_tool_use
                                ? "Supported"
                                : "Not declared"
                          }
                          tone={
                            model.trained_for_tool_use === true
                              ? "good"
                              : model.trained_for_tool_use === false
                                ? "warn"
                                : "neutral"
                          }
                        />
                        {model.vision ? <Spec label="Vision" value="Supported" /> : null}
                      </dl>
                      <div className="mt-3 flex flex-wrap items-center gap-2">
                        <Button
                          size="sm"
                          variant={model.is_loaded ? "secondary" : "primary"}
                          disabled={model.is_loaded || modelAction !== undefined}
                          busy={loadingThis}
                          onClick={() => void handleModelAction(model, "load")}
                        >
                          {loadingThis ? "Loading…" : "Load"}
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          disabled={!model.is_loaded || modelAction !== undefined}
                          busy={unloadingThis}
                          onClick={() => void handleModelAction(model, "unload")}
                        >
                          {unloadingThis ? "Unloading…" : "Unload"}
                        </Button>
                        {model.capabilities.length > 0 ? (
                          <span className="truncate font-mono text-[10px] text-muted" title={model.capabilities.join(", ")}>
                            {model.capabilities.join(" · ")}
                          </span>
                        ) : null}
                      </div>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>

      <Card>
        <CardHeader
          title="Fixed Benchmark Suite"
          subtitle={`${suites.length} suites · ${taskCount} fixed tasks. Choose all models and tests, or pick specific models, suites, and individual tasks.`}
          action={
            <div className="flex flex-wrap items-center justify-end gap-2">
              <Button size="sm" onClick={() => setSelectedTasks(new Set(taskIds))}>
                Select All Tests
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setSelectedTasks(new Set())}
              >
                Clear Tests
              </Button>
              <span className="font-mono text-[11px] text-muted">
                {selectedTasks.size} / {taskCount} tasks · {fullSuiteCount} / {suites.length} suites selected
              </span>
            </div>
          }
        />
        {suites.length === 0 ? (
          <EmptyState
            title="Suite definitions unavailable"
            message="The backend did not return the fixed suite definitions. Check that the FastAPI service is running."
          />
        ) : (
          <ul className="grid grid-cols-1 gap-px bg-line lg:grid-cols-2">
            {suites.map((suite) => {
              const suiteCount = selectedTaskCount(suite, selectedTasks);
              const suiteChecked = isSuiteFullySelected(suite, selectedTasks);
              const suitePartiallySelected = suiteCount > 0 && !suiteChecked;
              return (
                <li key={suite.id} className="bg-surface px-4 py-3">
                  <div className="flex items-start">
                    <label className="flex cursor-pointer items-start gap-3">
                      <input
                        type="checkbox"
                        checked={suiteChecked}
                        ref={(node) => {
                          if (node) node.indeterminate = suitePartiallySelected;
                        }}
                        onChange={() => toggleSuiteTasks(suite)}
                        aria-label={`Select all tasks in ${suite.title}`}
                        className={`mt-0.5 size-4 shrink-0 accent-sky-400 ${focusRing}`}
                      />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-ink">{suite.title}</span>
                          <Pill tone={suiteChecked ? "good" : suitePartiallySelected ? "warn" : "neutral"}>
                            {suiteCount} / {suite.task_count} tasks
                          </Pill>
                        </div>
                        <p className="mt-1 text-[11px] leading-relaxed text-muted">
                          {suite.description}
                        </p>
                      </div>
                    </label>
                  </div>
                  <ul className="mt-3 space-y-1.5 pl-7">
                    {suite.tasks.map((task) => (
                      <li key={task.id}>
                        <label className="flex cursor-pointer items-center gap-2 text-[11px]">
                          <input
                            type="checkbox"
                            checked={selectedTasks.has(task.id)}
                            onChange={() => toggleTask(task.id)}
                            aria-label={`Select task ${task.title}`}
                            className={`size-3.5 shrink-0 accent-sky-400 ${focusRing}`}
                          />
                          <span className="min-w-0 flex-1 text-ink/80">{task.title}</span>
                          <Pill tone="neutral">{categoryLabel(task.category)}</Pill>
                          {task.uses_tools ? (
                            <span className="font-mono text-[10px] text-accent">
                              {task.tool_env}
                            </span>
                          ) : null}
                        </label>
                      </li>
                    ))}
                  </ul>
                </li>
              );
            })}
          </ul>
        )}
        <div className="flex flex-col gap-3 border-t border-line px-4 py-3 sm:flex-row sm:flex-wrap sm:items-center">
          <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
            <label htmlFor="session-name" className="text-[11px] font-medium text-muted">
              Session:
            </label>
            <input
              id="session-name"
              type="text"
              maxLength={80}
              value={sessionName}
              onChange={(event) => setSessionName(event.target.value)}
              placeholder="Session name (timestamp added automatically)"
              className={`w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder:text-muted sm:w-64 ${focusRing}`}
            />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-medium text-muted">Runtime:</span>
            <div className="flex flex-wrap overflow-hidden rounded-md border border-line">
              {(
                [
                  { id: "native", label: "Native Provider" },
                  { id: "unsloth", label: "Unsloth Studio" },
                ] as const
              ).map((option) => (
                <button
                  key={option.id}
                  type="button"
                  onClick={() => setExecutionProvider(option.id)}
                  aria-pressed={executionProvider === option.id}
                  title={
                    option.id === "unsloth"
                      ? "Execute all selected models (including Ollama and LM Studio models) through Unsloth Studio"
                      : "Execute each model through its own discovered provider"
                  }
                  className={`px-2.5 py-1.5 text-[11px] font-medium transition-colors ${focusRing} ${
                    executionProvider === option.id
                      ? "bg-accent text-canvas"
                      : "bg-elevated text-muted hover:text-ink"
                  }`}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
          <Button
            variant="primary"
            onClick={() => void run("full")}
            busy={busy}
            disabled={llmModels.length === 0}
          >
            Run All Models &amp; All Tests
          </Button>
          <Button
            variant="secondary"
            onClick={() => void run("custom")}
            busy={busy}
            disabled={selected.size === 0 || selectedTasks.size === 0}
          >
            Run Selected ({selected.size} models · {selectedTasks.size} tasks)
          </Button>
          <span className="text-[11px] text-muted">
            Runs execute strictly sequentially. Memory is released between models.
          </span>
        </div>
      </Card>
    </div>
  );
}

function Spec({
  label,
  value,
  tone = "neutral",
}: {
  label: string;
  value?: string;
  tone?: "good" | "warn" | "neutral";
}) {
  const toneClass =
    tone === "good" ? "text-positive" : tone === "warn" ? "text-warning" : "text-ink";
  return (
    <div className="min-w-0">
      <dt className="text-[10px] tracking-wide text-muted uppercase">{label}</dt>
      <dd className={`truncate font-mono tabular-nums ${toneClass}`} title={value}>
        {value ?? "–"}
      </dd>
    </div>
  );
}
