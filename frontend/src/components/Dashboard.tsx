"use client";

import { useCallback, useEffect, useState } from "react";
import { API_BASE, getHealth } from "../lib/api";
import ComparisonTab from "./ComparisonTab";
import HardwareStrip from "./HardwareStrip";
import HistoryTab from "./HistoryTab";
import LiveMonitorTab from "./LiveMonitorTab";
import ModelsTab from "./ModelsTab";
import { Button, StatusDot, focusRing } from "./ui";

type TabKey = "models" | "live" | "comparison" | "history";

const TABS: { key: TabKey; label: string; caption: string }[] = [
  { key: "models", label: "Benchmark & Models", caption: "Discover and launch" },
  { key: "live", label: "Live Monitor", caption: "Sequential execution" },
  { key: "comparison", label: "Comparison & Advisor", caption: "When to use each model" },
  { key: "history", label: "Run History & Inspector", caption: "Past runs and task traces" },
];

export default function Dashboard() {
  const [activeTab, setActiveTab] = useState<TabKey>("models");
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [comparisonRunId, setComparisonRunId] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);

  const checkHealth = useCallback(async () => {
    try {
      await getHealth();
      setBackendOnline(true);
    } catch {
      setBackendOnline(false);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(checkHealth);
    const timer = setInterval(() => void checkHealth(), 5000);
    return () => clearInterval(timer);
  }, [checkHealth]);

  const handleRunStarted = useCallback((runId: string) => {
    setActiveRunId(runId);
    setActiveTab("live");
  }, []);

  const handleViewReport = useCallback((runId: string) => {
    setComparisonRunId(runId);
    setActiveTab("comparison");
  }, []);

  const refreshAll = useCallback(() => {
    setRefreshToken((value) => value + 1);
  }, []);

  return (
    <main className="mx-auto flex w-full max-w-[1600px] flex-col gap-4 px-3 py-4 sm:px-5 lg:px-8">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="font-mono text-[10px] font-semibold tracking-[0.25em] text-accent uppercase">
            Observability Console
          </p>
          <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink sm:text-2xl">
            Local LLM Benchmark
          </h1>
          <p className="mt-1 text-xs text-muted">
            Strictly sequential evaluation of Ollama and LM Studio models across a fixed eight-task suite.
          </p>
        </div>
        <div className="flex items-center gap-2 rounded-md border border-line bg-surface px-3 py-2">
          <StatusDot
            tone={backendOnline === null ? "neutral" : backendOnline ? "good" : "bad"}
          />
          <span className="font-mono text-[11px] text-muted">
            {backendOnline === null
              ? "Checking backend…"
              : backendOnline
                ? "Backend online"
                : "Backend offline"}
          </span>
          <span className="hidden font-mono text-[10px] text-muted/60 sm:inline">
            {API_BASE}
          </span>
        </div>
      </header>

      {backendOnline === false ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-warning/50 bg-warning/10 px-4 py-3"
        >
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-warning">FastAPI service is not reachable.</p>
            <p className="mt-1 text-xs leading-relaxed text-ink/80">
              Start the backend from the <code className="font-mono text-accent">backend/</code> directory, then retry:
            </p>
            <code className="mt-1 block overflow-x-auto rounded border border-line bg-canvas px-2 py-1 font-mono text-[11px] text-ink">
              uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
            </code>
          </div>
          <Button variant="secondary" size="sm" onClick={() => void checkHealth()}>
            Retry connection
          </Button>
        </div>
      ) : null}

      <HardwareStrip onModelsChanged={refreshAll} refreshToken={refreshToken} />

      <nav aria-label="Dashboard sections" className="flex flex-wrap gap-1 border-b border-line pb-px">
        {TABS.map((tab) => {
          const selected = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              id={`tab-${tab.key}`}
              aria-selected={selected}
              aria-controls={`panel-${tab.key}`}
              onClick={() => setActiveTab(tab.key)}
              className={`relative -mb-px rounded-t-md border-b-2 px-3 py-2 text-left text-xs font-semibold transition-colors ${focusRing} ${
                selected
                  ? "border-accent bg-elevated/60 text-ink"
                  : "border-transparent text-muted hover:bg-elevated/40 hover:text-ink"
              }`}
            >
              <span className="block">{tab.label}</span>
              <span className="mt-0.5 hidden text-[10px] font-normal text-muted/70 sm:block">
                {tab.caption}
              </span>
              {tab.key === "live" && activeRunId ? (
                <span className="absolute top-1.5 right-1.5 size-1.5 rounded-full bg-accent" />
              ) : null}
            </button>
          );
        })}
      </nav>

      <div
        role="tabpanel"
        id={`panel-${activeTab}`}
        aria-labelledby={`tab-${activeTab}`}
        className="min-w-0"
      >
        {activeTab === "models" ? (
          <ModelsTab
            onRunStarted={handleRunStarted}
            refreshToken={refreshToken}
          />
        ) : null}
        {activeTab === "live" ? (
          <LiveMonitorTab
            key={activeRunId ?? "no-run"}
            runId={activeRunId}
            onRunIdChange={setActiveRunId}
          />
        ) : null}
        {activeTab === "comparison" ? (
          <ComparisonTab
            key={comparisonRunId ?? "global"}
            initialRunId={comparisonRunId}
            onScopeChange={setComparisonRunId}
            refreshToken={refreshToken}
          />
        ) : null}
        {activeTab === "history" ? (
          <HistoryTab
            onViewReport={handleViewReport}
            onRunChanged={refreshAll}
            refreshToken={refreshToken}
          />
        ) : null}
      </div>

      <footer className="mt-2 flex flex-wrap justify-between gap-2 border-t border-line pt-3 font-mono text-[10px] text-muted/70">
        <span>Local LLM Benchmark Console · English UI</span>
        <span>Telemetry refreshes every 2 s while live polling is enabled.</span>
      </footer>
    </main>
  );
}
