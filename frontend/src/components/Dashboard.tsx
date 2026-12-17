"use client";

import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  API_BASE,
  getActiveRun,
  getAuthMe,
  getHealth,
  logout,
  onAuthExpired,
} from "../lib/api";
import type {
  AuthStatus,
  BenchmarkEvent,
  BenchmarkRunDetail,
} from "../lib/types";
import ComparisonTab from "./ComparisonTab";
import HardwareStrip from "./HardwareStrip";
import HistoryTab from "./HistoryTab";
import LiveMonitorTab from "./LiveMonitorTab";
import LoginScreen from "./LoginScreen";
import ModelFinderTab from "./ModelFinderTab";
import ModelsTab from "./ModelsTab";
import { Button, Card, Spinner, StatusDot, focusRing } from "./ui";

type TabKey = "models" | "live" | "finder" | "comparison" | "history";

const TABS: { key: TabKey; label: string; caption: string }[] = [
  { key: "models", label: "Benchmark & Models", caption: "Discover and launch" },
  { key: "live", label: "Live Monitor", caption: "Sequential execution" },
  { key: "finder", label: "Model Finder", caption: "Best models for your hardware" },
  { key: "comparison", label: "Comparison & Advisor", caption: "When to use each model" },
  { key: "history", label: "Run History & Inspector", caption: "Past runs and task traces" },
];

// If auth discovery fails while the backend is offline, keep the console usable.
const AUTH_OFFLINE: AuthStatus = {
  auth_enabled: false,
  authenticated: true,
};

type BackendStatus = "checking" | "online" | "offline";

export default function Dashboard() {
  const [auth, setAuth] = useState<AuthStatus | undefined>();
  const [activeTab, setActiveTab] = useState<TabKey>("models");
  const [backendStatus, setBackendStatus] = useState<BackendStatus>("checking");
  const [activeRunId, setActiveRunId] = useState<string | undefined>();
  const [activeRunSnapshot, setActiveRunSnapshot] =
    useState<BenchmarkRunDetail | undefined>();
  const [activeEvents, setActiveEvents] = useState<BenchmarkEvent[]>([]);
  const [comparisonRunId, setComparisonRunId] = useState<string | undefined>();
  const [refreshToken, setRefreshToken] = useState(0);
  const [signingOut, setSigningOut] = useState(false);
  const [discoveryTick, setDiscoveryTick] = useState(0);
  const activeRunChecked = useRef(false);
  const wasOnline = useRef(false);
  const tabRefs = useRef<Partial<Record<TabKey, HTMLButtonElement>>>({});

  useEffect(() => {
    let cancelled = false;
    void getAuthMe()
      .then((status) => {
        if (!cancelled) setAuth(status);
      })
      .catch(() => {
        if (!cancelled) setAuth(AUTH_OFFLINE);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(
    () =>
      onAuthExpired(() => {
        activeRunChecked.current = false;
        setActiveRunId(undefined);
        setActiveRunSnapshot(undefined);
        setActiveEvents([]);
        setAuth((previous) =>
          previous
            ? { ...previous, authenticated: false, username: undefined }
            : previous,
        );
      }),
    [],
  );

  const authReady = auth !== undefined && (!auth.auth_enabled || auth.authenticated);

  // Retry active-run discovery whenever the backend becomes reachable again,
  // so a brief outage does not permanently hide a run in progress.
  useEffect(() => {
    if (!authReady || backendStatus !== "online" || activeRunId) return;
    if (activeRunChecked.current) return;
    activeRunChecked.current = true;
    void getActiveRun()
      .then((response) => {
        if (response.active && response.run) {
          setActiveRunId(response.run.id);
          setActiveRunSnapshot(response.run);
          setActiveEvents(response.events);
        }
      })
      .catch(() => {
        // Leave the flag clear so the next connectivity change retries.
      })
      .finally(() => {
        activeRunChecked.current = false;
      });
  }, [authReady, backendStatus, discoveryTick, activeRunId]);

  useEffect(() => {
    const online = backendStatus === "online";
    if (online && !wasOnline.current) setDiscoveryTick((tick) => tick + 1);
    wasOnline.current = online;
  }, [backendStatus]);

  const checkHealth = useCallback(async () => {
    try {
      await getHealth();
      setBackendStatus("online");
    } catch {
      setBackendStatus("offline");
    }
  }, []);

  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | undefined;
    const start = () => {
      if (timer !== undefined) clearInterval(timer);
      if (document.hidden) return;
      void checkHealth();
      timer = setInterval(() => void checkHealth(), 5000);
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
      if (timer !== undefined) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [checkHealth]);

  const selectTab = useCallback((key: TabKey) => {
    setActiveTab(key);
    tabRefs.current[key]?.focus();
  }, []);

  const handleTabKeyDown = useCallback(
    (event: KeyboardEvent<HTMLButtonElement>, key: TabKey) => {
      const index = TABS.findIndex((tab) => tab.key === key);
      let next: number | undefined;
      if (event.key === "ArrowRight") next = (index + 1) % TABS.length;
      else if (event.key === "ArrowLeft") next = (index - 1 + TABS.length) % TABS.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = TABS.length - 1;
      if (next === undefined) return;
      const targetTab = TABS[next];
      if (!targetTab) return;
      event.preventDefault();
      selectTab(targetTab.key);
    },
    [selectTab],
  );

  const handleRunStarted = useCallback(
    (runId: string) => {
      setActiveRunSnapshot(undefined);
      setActiveEvents([]);
      setActiveRunId(runId);
      selectTab("live");
    },
    [selectTab],
  );

  const handleViewReport = useCallback(
    (runId: string) => {
      setComparisonRunId(runId);
      selectTab("comparison");
    },
    [selectTab],
  );

  const refreshAll = useCallback(() => {
    setRefreshToken((value) => value + 1);
  }, []);

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await logout();
    } catch {
      // Clear local state even when the backend is unreachable.
    } finally {
      activeRunChecked.current = false;
      setActiveRunId(undefined);
      setActiveRunSnapshot(undefined);
      setActiveEvents([]);
      setAuth((previous) => ({
        auth_enabled: previous?.auth_enabled ?? true,
        authenticated: false,
      }));
      setSigningOut(false);
    }
  };

  if (auth === undefined) {
    return (
      <main className="flex min-h-screen items-center justify-center px-4">
        <Card className="flex items-center gap-3 px-6 py-5">
          <Spinner />
          <span className="text-sm text-ink">Checking authentication…</span>
        </Card>
      </main>
    );
  }

  if (auth.auth_enabled && !auth.authenticated) {
    return <LoginScreen onAuthenticated={setAuth} />;
  }

  const snapshotMatches = activeRunSnapshot?.id === activeRunId;

  return (
    <main
      id="dashboard-root"
      className="mx-auto flex w-full max-w-[1600px] flex-col gap-4 px-3 py-4 sm:px-5 lg:px-8"
    >
      <a
        href="#dashboard-panel"
        className={`sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-[60] focus:rounded-md focus:bg-elevated focus:px-3 focus:py-2 focus:text-sm focus:text-ink ${focusRing}`}
      >
        Skip to dashboard content
      </a>
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="font-mono text-[10px] font-semibold tracking-[0.25em] text-accent uppercase">
            Observability Console
          </p>
          <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink sm:text-2xl">
            AI Local Bench
          </h1>
          <p className="mt-1 text-xs text-muted">
            Strictly sequential evaluation of Ollama, LM Studio, and Unsloth Studio models across fixed benchmark suites.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-surface px-3 py-2">
          <StatusDot
            tone={
              backendStatus === "checking"
                ? "neutral"
                : backendStatus === "online"
                  ? "good"
                  : "bad"
            }
          />
          <span className="font-mono text-[11px] text-muted">
            {backendStatus === "checking"
              ? "Checking backend…"
              : backendStatus === "online"
                ? "Backend online"
                : "Backend offline"}
          </span>
          <span className="hidden font-mono text-[10px] text-muted sm:inline">
            {API_BASE}
          </span>
          {auth.auth_enabled ? (
            <div className="flex items-center gap-2 border-l border-line pl-2">
              <span className="text-[11px] text-muted">
                Signed in as{" "}
                <span className="font-mono font-semibold text-ink">
                  {auth.username ?? "user"}
                </span>
              </span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void handleSignOut()}
                busy={signingOut}
              >
                Sign Out
              </Button>
            </div>
          ) : null}
        </div>
      </header>

      {backendStatus === "offline" ? (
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

      <div
        role="tablist"
        aria-label="Dashboard sections"
        className="grid grid-cols-2 gap-1.5 rounded-xl border border-line bg-surface p-1.5 sm:grid-cols-3 lg:grid-cols-5"
      >
        {TABS.map((tab) => {
          const selected = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              ref={(node) => {
                if (node) {
                  tabRefs.current[tab.key] = node;
                } else {
                  delete tabRefs.current[tab.key];
                }
              }}
              type="button"
              role="tab"
              id={`tab-${tab.key}`}
              aria-selected={selected}
              aria-controls="dashboard-panel"
              tabIndex={selected ? 0 : -1}
              onClick={() => setActiveTab(tab.key)}
              onKeyDown={(event) => handleTabKeyDown(event, tab.key)}
              className={`group relative flex flex-col justify-between rounded-lg border px-3 py-2 text-left text-xs transition-all ${focusRing} ${
                selected
                  ? "border-accent/50 bg-elevated text-ink shadow-sm"
                  : "border-transparent text-muted hover:border-line/70 hover:bg-elevated/40 hover:text-ink"
              }`}
            >
              <span className="flex items-center justify-between gap-2 font-semibold">
                <span className="truncate">{tab.label}</span>
                {tab.key === "live" && activeRunId ? (
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-accent/15 px-1.5 py-0.5 font-mono text-[9px] font-semibold tracking-wide text-accent uppercase">
                    <span className="size-1.5 animate-pulse rounded-full bg-accent" />
                    Active
                  </span>
                ) : null}
              </span>
              <span
                className={`mt-0.5 hidden truncate text-[10px] font-normal sm:block ${
                  selected ? "text-ink/70" : "text-muted"
                }`}
              >
                {tab.caption}
              </span>
              {selected ? (
                <span
                  aria-hidden="true"
                  className="mt-1.5 block h-0.5 w-8 rounded-full bg-accent"
                />
              ) : null}
            </button>
          );
        })}
      </div>

      <div
        role="tabpanel"
        id="dashboard-panel"
        aria-labelledby={`tab-${activeTab}`}
        tabIndex={-1}
        className="min-w-0"
      >
        {activeTab === "models" ? (
          <ModelsTab
            onRunStarted={handleRunStarted}
            onModelsChanged={refreshAll}
            refreshToken={refreshToken}
          />
        ) : null}
        {activeTab === "live" ? (
          <LiveMonitorTab
            key={activeRunId ?? "no-run"}
            runId={activeRunId}
            onRunIdChange={setActiveRunId}
            initialEvents={snapshotMatches ? activeEvents : []}
            initialRun={snapshotMatches ? activeRunSnapshot : undefined}
          />
        ) : null}
        {activeTab === "finder" ? (
          <ModelFinderTab
            onRunStarted={handleRunStarted}
            onModelsChanged={refreshAll}
            refreshToken={refreshToken}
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

      <footer className="mt-2 flex flex-wrap justify-between gap-2 border-t border-line pt-3 font-mono text-[10px] text-muted">
        <span>AI Local Bench · English UI</span>
        <span>Telemetry refreshes every 2 s while live polling is enabled.</span>
      </footer>
    </main>
  );
}
