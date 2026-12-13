"use client";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en">
      <body style={{ margin: 0, background: "#0b0f17", color: "#e7eef9", fontFamily: "system-ui, sans-serif" }}>
        <main style={{ maxWidth: 640, margin: "15vh auto", padding: "0 20px" }}>
          <h1 style={{ fontSize: 20 }}>The dashboard could not start.</h1>
          <p style={{ color: "#93a4bd", lineHeight: 1.6 }}>
            A critical error interrupted the application. Reload to try again.
          </p>
          <p style={{ fontFamily: "monospace", fontSize: 12, color: "#93a4bd" }}>
            {error.message}
          </p>
          <button
            type="button"
            onClick={reset}
            style={{ marginTop: 20, padding: "8px 14px", background: "#38bdf8", color: "#0b0f17", border: 0, borderRadius: 6, cursor: "pointer" }}
          >
            Try again
          </button>
        </main>
      </body>
    </html>
  );
}
