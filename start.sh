#!/bin/sh
# Start the AI Local Bench backend and frontend together on POSIX systems.
# Both servers are stopped when either exits or when this script is interrupted.
set -eu

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
prod=0

usage() {
    printf 'Usage: %s [--prod]\n' "$0"
    printf '  --prod  Build the frontend first and serve the production bundle.\n'
}

case "${1:-}" in
    '') ;;
    --prod|-Prod) prod=1 ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
esac

if command -v python3 >/dev/null 2>&1; then
    python_bin=python3
elif command -v python >/dev/null 2>&1; then
    python_bin=python
else
    printf 'Required command not found: python3 (or python)\n' >&2
    exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
    printf 'Required command not found: npm\n' >&2
    exit 1
fi

if [ "$prod" -eq 1 ]; then
    printf 'Building the production frontend bundle...\n'
    (cd "$repo_root/frontend" && npm run build)
    frontend_cmd='start'
else
    frontend_cmd='dev'
fi

backend_pid=''
frontend_pid=''

stop_servers() {
    trap - INT TERM EXIT
    printf 'Stopping both servers...\n'
    for pid in "$backend_pid" "$frontend_pid"; do
        [ -n "$pid" ] || continue
        # npm spawns a Next.js child; stop children before the parent exits and reparents them.
        if command -v pkill >/dev/null 2>&1; then
            pkill -TERM -P "$pid" 2>/dev/null || true
        fi
        kill -TERM "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
}
trap stop_servers INT TERM EXIT

(cd "$repo_root/backend" && exec "$python_bin" -m uvicorn app.main:app --host 127.0.0.1 --port 8000) &
backend_pid=$!

(cd "$repo_root" && exec npm --prefix frontend run "$frontend_cmd" -- --hostname 127.0.0.1 --port 3000) &
frontend_pid=$!

printf '\nBackend:  http://127.0.0.1:8000  (PID %s)\n' "$backend_pid"
printf 'Frontend: http://127.0.0.1:3000  (PID %s)\n' "$frontend_pid"
printf 'Press Ctrl+C to stop both servers.\n\n'

while :; do
    kill -0 "$backend_pid" 2>/dev/null || break
    kill -0 "$frontend_pid" 2>/dev/null || break
    sleep 1
done
