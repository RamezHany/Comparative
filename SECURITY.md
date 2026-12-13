# Security Policy

This project is designed to run on a single machine. The backend listens on `127.0.0.1:8000` and the frontend on `127.0.0.1:3000`. Both servers bind to loopback so they are not reachable from other devices by default. Keep that binding unless you have a specific reason to change it, and never expose either port directly to the internet.

## Supported versions

Security fixes are applied to the latest release and the current `master` branch. Please update before reporting an issue that may already be fixed.

## Credential handling

Dashboard access is protected by a local username, password, and signed session secret. All three are read from the environment with a `BENCH_` prefix and can be supplied in a local `backend/.env` file copied from `backend/.env.example`.

| Variable | What to do |
| --- | --- |
| `BENCH_AUTH_USERNAME` | Choose a username for local dashboard access. Keep it out of commits and screenshots. |
| `BENCH_AUTH_PASSWORD` | Use a strong, unique password. Do not reuse a password from another service. |
| `BENCH_AUTH_SECRET` | Set a long random value used to sign the session cookie. Generate a new one if it may have leaked. |

Rules for these values:

- Never commit `backend/.env`, `.env` files, or any file containing the three values. Check `git status` before committing, and review pull request diffs for accidental secrets.
- Do not paste credentials into issues, pull requests, logs, screenshots, or benchmark exports. Sanitize output before sharing it.
- If a credential is committed by mistake, rotate it immediately and rewrite or purge it from history before the repository is used publicly.
- Local configuration is yours. The project does not transmit credentials to Ollama, LM Studio, or any external service.
- The SQLite results database stores benchmark outputs and telemetry, not authentication secrets. Treat shared exports as potentially sensitive because model outputs can contain text you supplied.

## Reporting a vulnerability

Report security issues privately through GitHub, not in a public issue.

1. On the repository page, open the **Security** tab.
2. Select **Report a vulnerability** to open GitHub's private vulnerability reporting form.
3. Describe the issue, the affected component, the steps to reproduce, and the potential impact. Include your OS, Python and Node versions, and the versions of Ollama and LM Studio if relevant.
4. Do not include your real credentials. Use placeholders in any example configuration.

If private reporting is not enabled for this repository, contact a maintainer privately through GitHub instead of posting the details publicly. Please give maintainers time to confirm and fix the issue before any public disclosure.

## Scope

The following are in scope:

- Session authentication and credential handling.
- Unsafe network binding or cross-origin configuration.
- Unsafe handling of tool sandbox inputs and generated code execution.
- Injection or path traversal issues in discovery, storage, or CSV export.

Out of scope:

- Vulnerabilities in Ollama, LM Studio, or their CLI tools. Report those to their respective projects.
- Issues that require deliberately exposing the loopback services to an untrusted network.
- Social engineering and physical access to the host.

For non-security bugs, use [the bug report template](.github/ISSUE_TEMPLATE/bug_report.md).
