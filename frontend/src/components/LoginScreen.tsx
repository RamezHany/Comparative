"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import { ApiError, login } from "../lib/api";
import type { AuthStatus } from "../lib/types";
import { Button, Card, ErrorNote, focusRing } from "./ui";

interface LoginScreenProps {
  onAuthenticated: (status: AuthStatus) => void;
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 401) {
    return "Invalid username or password. Check the credentials in backend/.env and try again.";
  }
  if (error instanceof ApiError && error.status === 0) {
    return "The backend service is unreachable. Start the FastAPI service and try again.";
  }
  return error instanceof Error ? error.message : "Sign in failed.";
}

export default function LoginScreen({ onAuthenticated }: LoginScreenProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const status = await login({ username, password });
      onAuthenticated(status);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-10">
      <Card className="w-full max-w-md">
        <header className="border-b border-line px-6 py-5">
          <p className="font-mono text-[10px] font-semibold tracking-[0.25em] text-accent uppercase">
            Observability Console
          </p>
          <h1 className="mt-2 text-xl font-semibold tracking-tight text-ink">
            Sign in to the Benchmark Console
          </h1>
          <p className="mt-2 text-xs leading-relaxed text-muted">
            Authentication is enabled. Sign in to view live telemetry, launch
            benchmarks, and inspect reports.
          </p>
        </header>

        <form
          onSubmit={(event) => void submit(event)}
          className="flex flex-col gap-4 px-6 py-5"
        >
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] font-semibold tracking-wider text-muted uppercase">
              Username
            </span>
            <input
              type="text"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
              placeholder="Username"
              aria-label="Username"
              className={`w-full rounded-md border border-line bg-canvas px-3 py-2 text-sm text-ink placeholder:text-muted/60 ${focusRing}`}
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] font-semibold tracking-wider text-muted uppercase">
              Password
            </span>
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
              placeholder="Password"
              aria-label="Password"
              className={`w-full rounded-md border border-line bg-canvas px-3 py-2 text-sm text-ink placeholder:text-muted/60 ${focusRing}`}
            />
          </label>

          {error ? <ErrorNote message={error} /> : null}

          <Button type="submit" variant="primary" busy={busy} className="w-full">
            Sign In
          </Button>

          <p className="text-[11px] leading-relaxed text-muted">
            Credentials come from <code className="font-mono text-accent">backend/.env</code>:{" "}
            <code className="font-mono text-ink">BENCH_AUTH_USERNAME</code> and{" "}
            <code className="font-mono text-ink">BENCH_AUTH_PASSWORD</code>.
          </p>
        </form>
      </Card>
    </main>
  );
}
