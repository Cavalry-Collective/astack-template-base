#!/usr/bin/env bash
# Sourceable helper: fill unset credential vars from the agent's .env.
#
# Why this exists
# ---------------
# Hermes injects a skill's `required_environment_variables` into the sandbox by
# registering them in a ContextVar-backed allowlist (tools/env_passthrough.py).
# `skill_view` does the registering. When the model loads several skills in ONE
# parallel tool batch, each call runs under `contextvars.copy_context()`
# (tools/thread_context.py). If the allowlist ContextVar is still unset at that
# point -- i.e. this is the session's FIRST skill_view -- the worker creates its
# own set and `.set()`s it into the throwaway copy. The parent context never sees
# it, and NO credential reaches the sandbox for the rest of that session.
#
# Verified on v0.21.1, 2026-09-12:
#   ctx = contextvars.copy_context()
#   ctx.run(lambda: register_env_passthrough(['X']))  ->  is_env_passthrough('X') == False
# A sequential skill_view primes the ContextVar first, so the same code works --
# which is why crons (skills attached up front) never hit it and interactive
# sessions do, intermittently.
#
# So every wrapper reads the file itself, the same way cron `--script` scripts do
# (pa/scripts/monthly_report/report_common.py::load_env_fallback). Values are
# never printed.
#
# Usage (inside a wrapper, before the credential check):
#   . /opt/data/scripts/env-fallback.sh 2>/dev/null || true
#   command -v hermes_env_fallback >/dev/null && hermes_env_fallback VAR_A VAR_B
#
# Override the file with HERMES_ENV_FILE (tests).

hermes_env_fallback() {
  local env_file="${HERMES_ENV_FILE:-/opt/data/.env}"
  local var line key val
  local -a missing=()

  for var in "$@"; do
    if [ -z "${!var:-}" ]; then
      missing+=("$var")
    fi
  done
  [ "${#missing[@]}" -gt 0 ] || return 0
  [ -r "$env_file" ] || return 0

  while IFS= read -r line || [ -n "$line" ]; do
    # Strip leading whitespace and an optional `export ` prefix.
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line#export }"
    case "$line" in
      ''|'#'*) continue ;;
      *'='*) ;;
      *) continue ;;
    esac
    key="${line%%=*}"
    val="${line#*=}"           # split on the FIRST '=' only: values may contain '='
    key="${key%"${key##*[![:space:]]}"}"
    case " ${missing[*]} " in *" $key "*) ;; *) continue ;; esac
    # Trim surrounding whitespace/CR, then one matching pair of surrounding quotes
    # (same order as report_common.load_env_fallback, so the two agree).
    val="${val%$'\r'}"
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac
    export "$key=$val"
  done < "$env_file"
  return 0
}
