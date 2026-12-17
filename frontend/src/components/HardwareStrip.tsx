"use client";

import { useCallback, useEffect, useState } from "react";
import {
  getHardwareCurrent,
  getLifecycleStatus,
  unloadAllModels,
} from "../lib/api";
import { clampPercent, mbToGb, num, percent, timestamp } from "../lib/format";
import type { HardwareSnapshot, LifecycleStatus } from "../lib/types";
import {
  Button,
  Card,
  ErrorNote,
  Meter,
  Metric,
  Pill,
  Spinner,
  StatusDot,
  focusRing,
} from "./ui";

interface HardwareStripProps {
  onModelsChanged: () => void;
  refreshToken: number;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Telemetry request failed.";
}

export default function HardwareStrip({
  onModelsChanged,
  refreshToken,
}: HardwareStripProps) {
  const [live, setLive] = useState(true);
  const [snapshot, setSnapshot] = useState<HardwareSnapshot | undefined>();
  const [lifecycle, setLifecycle] = useState<LifecycleStatus | undefined>();
  const [error, setError] = useState<string | undefined>();
  const [unloading, setUnloading] = useState(false);

  const poll = useCallback(async () => {
    try {
      const [hardware, status] = await Promise.all([
        getHardwareCurrent(),
        getLifecycleStatus(),
      ]);
      setSnapshot(hardware);
      setLifecycle(status);
      setError(undefined);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | undefined;
    const start = () => {
      if (timer !== undefined) clearInterval(timer);
      if (!live || document.hidden) return;
      void poll();
      timer = setInterval(() => void poll(), 2000);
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
  }, [live, poll, refreshToken]);

  const handleUnloadAll = async () => {
    setUnloading(true);
    try {
      const result = await unloadAllModels();
      setLifecycle(result.lifecycle);
      setError(
        result.error ?? (result.success ? undefined : "Unload all did not complete."),
      );
      onModelsChanged();
      await poll();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setUnloading(false);
    }
  };

  const loaded: { provider: string; key: string }[] = [
    ...(lifecycle?.loaded_ollama ?? []).map((key) => ({ provider: "Ollama", key })),
    ...(lifecycle?.loaded_lmstudio ?? []).map((key) => ({ provider: "LM Studio", key })),
    ...(lifecycle?.loaded_unsloth ?? []).map((key) => ({ provider: "Unsloth", key })),
  ];
  const unreachableProviders = lifecycle?.unreachable_providers ?? [];
  const isClean = lifecycle?.clean ?? (loaded.length === 0 && unreachableProviders.length === 0);

  return (
    <Card className="overflow-hidden">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-elevated/40 px-4 py-2">
        <div className="flex items-center gap-2">
          <StatusDot tone={error ? "bad" : live ? "good" : "neutral"} />
          <h2 className="text-xs font-semibold tracking-widest text-ink uppercase">
            Hardware &amp; Memory Telemetry
          </h2>
          <span className="font-mono text-[10px] text-muted">
            {snapshot ? timestamp(snapshot.timestamp) : "awaiting first sample"}
          </span>
        </div>
        <button
          type="button"
          aria-label="Live telemetry polling"
          aria-pressed={live}
          onClick={() => setLive((value) => !value)}
          className={`inline-flex items-center gap-1.5 rounded border border-line px-2 py-1 font-mono text-[10px] uppercase tracking-wide text-muted transition-colors hover:text-ink ${focusRing}`}
        >
          <StatusDot tone={live ? "good" : "neutral"} />
          {live ? "Live · 2 s" : "Paused"}
        </button>
      </header>

      {error ? (
        <div className="px-4 pt-3">
          <ErrorNote message={`Telemetry unavailable: ${error}`} />
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-px bg-line sm:grid-cols-2 xl:grid-cols-4">
        <div className="bg-surface px-4 py-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
              CPU
            </h3>
            <span className="font-mono text-sm font-semibold tabular-nums text-ink">
              {snapshot ? percent(snapshot.cpu_percent) : "–"}
            </span>
          </div>
          <Meter
            value={clampPercent(snapshot?.cpu_percent)}
            label="CPU usage percentage"
            tone={snapshot && snapshot.cpu_percent > 85 ? "warn" : "accent"}
            className="mt-2"
          />
          <div className="mt-3 flex flex-wrap gap-x-6 gap-y-2">
            <Metric
              label="Frequency"
              value={snapshot ? num(snapshot.cpu_freq_mhz, 0) : "–"}
              unit="MHz"
            />
            <Metric
              label="Logical cores"
              value={snapshot ? snapshot.cpu_cores : "–"}
            />
          </div>
        </div>

        <div className="bg-surface px-4 py-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
              System RAM
            </h3>
            <span className="font-mono text-sm font-semibold tabular-nums text-ink">
              {snapshot
                ? `${mbToGb(snapshot.ram_used_mb)} / ${mbToGb(snapshot.ram_total_mb)} GB`
                : "–"}
            </span>
          </div>
          <Meter
            value={clampPercent(snapshot?.ram_percent)}
            label="System RAM usage percentage"
            tone="accent"
            className="mt-2"
          />
          <div className="mt-3 flex flex-wrap gap-x-6 gap-y-2">
            <Metric label="Used" value={snapshot ? percent(snapshot.ram_percent) : "–"} />
            <Metric
              label="Available"
              value={snapshot ? mbToGb(snapshot.ram_available_mb) : "–"}
              unit="GB"
            />
          </div>
        </div>

        <div className="bg-surface px-4 py-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
              GPU
            </h3>
            {snapshot?.gpu_available ? (
              <Pill tone="good">{snapshot.gpu_backend ?? "Detected"}</Pill>
            ) : (
              <Pill tone="neutral">
                {snapshot?.gpu_backend === "unsupported" ? "Not supported" : "Not detected"}
              </Pill>
            )}
          </div>
          {snapshot?.gpu_available ? (
            <>
              <p
                className="mt-2 truncate font-mono text-xs text-ink"
                title={snapshot.gpu_name ?? "NVIDIA GPU"}
              >
                {snapshot.gpu_name ?? "NVIDIA GPU"}
              </p>
              <Meter
                value={clampPercent(snapshot.vram_percent)}
                label="GPU VRAM usage percentage"
                tone={snapshot.vram_percent && snapshot.vram_percent > 90 ? "warn" : "accent"}
                className="mt-2"
              />
              <div className="mt-3 grid grid-cols-3 gap-2">
                <Metric
                  label="VRAM used"
                  value={num(snapshot.vram_used_mb, 0)}
                  unit="MB"
                />
                <Metric
                  label="VRAM total"
                  value={num(snapshot.vram_total_mb, 0)}
                  unit="MB"
                />
                <Metric
                  label="Utilization"
                  value={percent(snapshot.gpu_util_percent)}
                />
              </div>
              <div className="mt-2">
                <Metric
                  label="Temperature"
                  value={num(snapshot.gpu_temp_c, 0)}
                  unit="°C"
                />
              </div>
            </>
          ) : (
            <p className="mt-3 text-xs leading-relaxed text-muted">
              No NVIDIA GPU detected. CPU-only inference will be reported with host metrics.
            </p>
          )}
        </div>

        <div className="bg-surface px-4 py-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
              Memory Lock / Residency
            </h3>
            {unloading ? (
              <Pill tone="warn">
                <Spinner />
                Unloading…
              </Pill>
            ) : (
              <Pill tone={isClean ? "good" : "warn"}>
                {isClean
                  ? "Clean (0 loaded)"
                  : unreachableProviders.length > 0 && loaded.length === 0
                    ? `Unreachable (${unreachableProviders.join(", ")})`
                    : `${loaded.length} loaded`}
              </Pill>
            )}
          </div>
          <div className="mt-2 flex min-h-9 flex-wrap items-center gap-1.5">
            {unloading ? (
              <span
                role="status"
                className="inline-flex items-center gap-2 text-xs text-warning"
              >
                <Spinner />
                Releasing resident models and verifying clean memory…
              </span>
            ) : loaded.length === 0 ? (
              <span className="text-xs text-muted">
                {unreachableProviders.length > 0
                  ? "Provider unreachable; memory residency cannot be verified."
                  : "No model is occupying inference memory."}
              </span>
            ) : (
              loaded.map((entry) => (
                <Pill key={`${entry.provider}-${entry.key}`} tone="warn" title={entry.key}>
                  {entry.provider}: <span className="font-mono">{entry.key}</span>
                </Pill>
              ))
            )}
          </div>
          <p className="mt-2 text-[11px] leading-relaxed text-muted">
            Only one model may reside in memory at a time. Unload before manual inspection.
          </p>
          <div className="mt-3">
            <Button
              variant="danger"
              size="sm"
              onClick={() => void handleUnloadAll()}
              disabled={isClean || unloading}
              busy={unloading}
              aria-label="Unload all models from memory"
            >
              {unloading ? "Unloading All Models…" : "Unload All Models"}
            </Button>
          </div>
        </div>
      </div>
    </Card>
  );
}
