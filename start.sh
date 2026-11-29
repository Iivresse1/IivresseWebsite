#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
backend="$root/introduceAI/src/introduceAI"

case "${1:-}" in
  ""|--install-only) ;;
  *) printf 'Usage: %s [--install-only]\n' "$0" >&2; exit 2 ;;
esac

cd -- "$backend"
if [[ ! -f .env ]]; then
  printf 'Missing configuration: %s/.env\n' "$backend" >&2
  exit 1
fi
chmod 600 .env
mkdir -p knowledge

uv_bin=$(command -v uv || true)
if [[ -z "$uv_bin" ]]; then
  uv_bin="$HOME/.local/bin/uv"
  if [[ ! -x "$uv_bin" ]]; then
    if ! command -v curl >/dev/null; then
      printf 'Install curl and ca-certificates, then run this command again.\n' >&2
      exit 1
    fi
    installer=$(mktemp)
    trap 'rm -f -- "$installer"' EXIT
    curl --fail --silent --show-error --location --proto '=https' \
      https://astral.sh/uv/0.13.0/install.sh --output "$installer"
    UV_INSTALL_DIR="$HOME/.local/bin" UV_NO_MODIFY_PATH=1 sh "$installer"
    rm -f -- "$installer"
    trap - EXIT
  fi
fi

UV_PROJECT_ENVIRONMENT="$backend/.venv" "$uv_bin" sync --locked --no-dev --python 3.13
if [[ "${1:-}" == "--install-only" ]]; then
  exit 0
fi

exec "$backend/.venv/bin/python" -m uvicorn service.demo:app \
  --host "${INTRODUCEAI_HOST:-127.0.0.1}" --port "${INTRODUCEAI_PORT:-8000}" \
  --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
