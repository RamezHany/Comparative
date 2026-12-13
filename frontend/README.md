# Frontend

This directory contains the Next.js dashboard for AI Local Bench. It is a
loopback-only frontend: it talks to the FastAPI backend on `127.0.0.1:8000` and
is not intended for public deployment.

For setup and commands, use the repository documentation instead of this file:

- [Root README](../README.md) — quick start, configuration and API overview.
- [CONTRIBUTING.md](../CONTRIBUTING.md) — prerequisites, coding standards and gates.
- [Usage Guide](../docs/USAGE_GUIDE.md) — launching the app and using the dashboard.
- [Code Reference](../docs/CODE_REFERENCE.md) — component and module map.

Common commands from the repository root:

```sh
npm --prefix frontend ci
npm --prefix frontend run dev -- --hostname 127.0.0.1 --port 3000
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

Node.js 20.19 or newer is required (22 LTS recommended).
