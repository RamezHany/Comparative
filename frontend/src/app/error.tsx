"use client";

import { Button, Card } from "../components/ui";

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="flex min-h-screen items-center justify-center px-4">
      <Card className="w-full max-w-lg px-6 py-5">
        <p className="font-mono text-[10px] font-semibold tracking-[0.25em] text-accent uppercase">
          Dashboard error
        </p>
        <h1 className="mt-2 text-xl font-semibold text-ink">
          The dashboard could not be displayed.
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          An unexpected problem interrupted rendering. Your benchmark results are
          stored on disk and are not affected. Try again, and if the problem
          continues check that the backend is running at the configured address.
        </p>
        {error.message ? (
          <p className="mt-3 rounded border border-line bg-canvas px-3 py-2 font-mono text-[11px] text-muted">
            {error.message}
          </p>
        ) : null}
        <div className="mt-4 flex flex-wrap gap-2">
          <Button onClick={reset}>Try again</Button>
          <Button variant="ghost" onClick={() => window.location.reload()}>
            Reload page
          </Button>
        </div>
      </Card>
    </main>
  );
}
