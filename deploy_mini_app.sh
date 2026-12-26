#!/usr/bin/env bash
# Called after runtime readiness. Only the isolated nginx helper needs root.
set -Eeuo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
install_dir="${1:?install directory}"
service_user="${2:?service user}"
shift 2
runtime() {
  runuser -u "$service_user" -- env HOME="$install_dir" bash -c '
    set -e
    cd "$1"
    set -a
    source ./.env
    set +a
    exec .venv/bin/python -m messenger.mini_launch "$2"
  ' _ "$install_dir" "$1"
}
plan="$(runtime plan)"
case "$plan" in
  '{"mode":"off"}'|'{"mode":"unconfigured"}')
    runtime disable
    echo "Mini App · отключено или нет публичного домена. Комплект PNG доступен." >&2
    printf '%s\n' disabled
    exit 0 ;;
esac
if /usr/bin/python3 -I "$root/configure_mini_nginx.py" "$plan" "$@" >&2; then
  status="$(runtime enable)"
  case "$status" in
    telegram|max|telegram,max|pending) ;;
    *) exit 1 ;;
  esac
  if [[ "$plan" == *'"platforms":['*'"max"'* && "$status" != *max* ]]; then
    echo "Mini App MAX · не удалось определить публичное имя бота." >&2
    [[ "$plan" != *'"mode":"required"'* ]] || exit 1
    status="pending-max"
  fi
  printf '%s\n' "$status"
else
  code=$?
  runtime disable
  echo "Mini App · ссылки скрыты до успешной проверки. Комплект PNG доступен." >&2
  if [[ "$code" != 2 || "$plan" == *'"mode":"required"'* ]]; then exit "$code"; fi
  printf '%s\n' pending
fi
