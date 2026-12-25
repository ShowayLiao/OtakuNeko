#!/usr/bin/env bash
# OtakuNeko Cloud stateful short invite-code helper (RFC-04, Scheme A CLI).
#
# Runs `otakuneko-trial-admin issue` inside the running Compose `backend`
# container, persists only keyed HMAC-SHA256 digests in PostgreSQL, checks the
# global trial budget gate, and writes a 0600 CSV/JSON distribution ledger on
# the host outside tracked Git paths.
#
# Usage:
#   bash deploy/cloud/issue-invites.sh --channel wx --count 10 --budget-cny 2
#   bash deploy/cloud/issue-invites.sh --batch beta_20261224_01 --count 5 --budget-cny 5 --expires-days 30
#
# Never commit generated CSV/JSON manifests to Git.
set -euo pipefail

ENV_FILE=".env.cloud"
COMPOSE_FILE="compose.cloud.yml"
PREVIEW_COMPOSE_FILE=""
PROJECT_NAME=""
CHANNEL=""
BATCH=""
COUNT=""
BUDGET_CNY=""
PROFILE="deepseek_chat"
EXPIRES_DAYS="30"
OUT_DIR=".local/trial-manifests"
PYTHON_BIN="${PYTHON_BIN:-python3}"

usage() {
    cat <<'EOF'
Usage: bash deploy/cloud/issue-invites.sh [options]

Required:
  --channel NAME | --batch ID   Channel (auto-allocates <channel>_<YYYYMMDD>_<NN>)
                                or explicit unique batch id
  --count N                     Number of NEKO-XXXX-XXXX codes to issue
  --budget-cny AMOUNT           Per-code CNY budget (up to 6 decimal places)

Optional:
  --profile ID                  Trial profile id (default: deepseek_chat)
  --expires-days N              Expiry window in days (default: 30; 0 = no expiry)
  --env-file FILE               Compose env file (default: .env.cloud)
  --compose-file FILE           Base compose file (default: compose.cloud.yml)
  --override-file FILE          Optional compose override (e.g. compose.cloud-preview.yml)
  --project-name NAME           Optional compose project name
  --out-dir DIR                 Host directory for 0600 CSV/JSON manifests (default: .local/trial-manifests)
  -h, --help                    Show this help
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --channel) CHANNEL="${2:?missing value for --channel}"; shift 2 ;;
        --batch) BATCH="${2:?missing value for --batch}"; shift 2 ;;
        --count) COUNT="${2:?missing value for --count}"; shift 2 ;;
        --budget-cny) BUDGET_CNY="${2:?missing value for --budget-cny}"; shift 2 ;;
        --profile) PROFILE="${2:?missing value for --profile}"; shift 2 ;;
        --expires-days) EXPIRES_DAYS="${2:?missing value for --expires-days}"; shift 2 ;;
        --env-file) ENV_FILE="${2:?missing value for --env-file}"; shift 2 ;;
        --compose-file) COMPOSE_FILE="${2:?missing value for --compose-file}"; shift 2 ;;
        --override-file) PREVIEW_COMPOSE_FILE="${2:?missing value for --override-file}"; shift 2 ;;
        --project-name) PROJECT_NAME="${2:?missing value for --project-name}"; shift 2 ;;
        --out-dir) OUT_DIR="${2:?missing value for --out-dir}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "issue-invites.sh: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -n "$CHANNEL" ] && [ -n "$BATCH" ]; then
    echo "issue-invites.sh: specify only one of --channel or --batch" >&2
    exit 2
fi
if [ -z "$CHANNEL" ] && [ -z "$BATCH" ]; then
    echo "issue-invites.sh: --channel or --batch is required" >&2
    exit 2
fi
if [ -z "$COUNT" ] || [ -z "$BUDGET_CNY" ]; then
    echo "issue-invites.sh: --count and --budget-cny are required" >&2
    exit 2
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "issue-invites.sh: python3 is required (set PYTHON_BIN to override)" >&2
    exit 2
fi
if [ ! -f "$ENV_FILE" ]; then
    echo "issue-invites.sh: env file not found: $ENV_FILE" >&2
    exit 2
fi

COMPOSE_CMD=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
if [ -n "$PREVIEW_COMPOSE_FILE" ]; then
    COMPOSE_CMD+=(-f "$PREVIEW_COMPOSE_FILE")
fi
if [ -n "$PROJECT_NAME" ]; then
    COMPOSE_CMD+=(-p "$PROJECT_NAME")
fi

ISSUE_ARGS=(otakuneko-trial-admin issue --count "$COUNT" --budget-cny "$BUDGET_CNY" --profile "$PROFILE" --json)
if [ -n "$CHANNEL" ]; then
    ISSUE_ARGS+=(--channel "$CHANNEL")
else
    ISSUE_ARGS+=(--batch "$BATCH")
fi
if [ "$EXPIRES_DAYS" != "0" ]; then
    ISSUE_ARGS+=(--expires-days "$EXPIRES_DAYS")
fi

umask 077
mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR" 2>/dev/null || true

TMP_JSON="$(mktemp "${OUT_DIR}/.issue.XXXXXX.json")"
cleanup() {
    rm -f "$TMP_JSON"
}
trap cleanup EXIT

"${COMPOSE_CMD[@]}" exec -T backend "${ISSUE_ARGS[@]}" > "$TMP_JSON"

COMPOSE_HINT="docker compose"
if [ -n "$PROJECT_NAME" ]; then
    COMPOSE_HINT+=" -p $PROJECT_NAME"
fi
COMPOSE_HINT+=" --env-file $ENV_FILE -f $COMPOSE_FILE"
if [ -n "$PREVIEW_COMPOSE_FILE" ]; then
    COMPOSE_HINT+=" -f $PREVIEW_COMPOSE_FILE"
fi

"$PYTHON_BIN" - "$TMP_JSON" "$OUT_DIR" "$CHANNEL" "$COMPOSE_HINT" <<'PY'
from __future__ import annotations

import csv
import json
import os
import stat
import sys
from decimal import Decimal
from pathlib import Path

tmp_path = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
channel = sys.argv[3]
compose_hint = sys.argv[4]

payload = json.loads(tmp_path.read_text(encoding="utf-8"))
batch = str(payload["batch"])
profile = str(payload["profile"])
budget_micro = int(payload["budget_micro"])
budget_cny = format((Decimal(budget_micro) / Decimal(1_000_000)).normalize(), "f")
if "." in budget_cny:
    budget_cny = budget_cny.rstrip("0").rstrip(".")
expires_at = "" if payload.get("expires_at") is None else str(payload["expires_at"])

json_path = out_dir / f"{batch}.json"
csv_path = out_dir / f"{batch}.csv"

json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
os.chmod(json_path, stat.S_IRUSR | stat.S_IWUSR)

with csv_path.open("w", encoding="utf-8", newline="") as handle:
    writer = csv.writer(handle, lineterminator="\n")
    writer.writerow(["cid", "code", "batch", "profile", "budget_cny", "expires_at", "recipient", "channel", "notes"])
    for item in payload["codes"]:
        writer.writerow([item["cid"], item["code"], batch, profile, budget_cny, expires_at, "", channel, ""])
os.chmod(csv_path, stat.S_IRUSR | stat.S_IWUSR)

print(f"Batch:   {batch}")
print(f"Profile: {profile}  Budget: CNY {budget_cny}  Expires: {expires_at or 'never'}")
print(f"CSV:     {csv_path} (0600, keep out of Git)")
print(f"JSON:    {json_path} (0600, keep out of Git)")
print("")
for item in payload["codes"]:
    print(f"{item['cid']}  {item['code']}")

if not payload.get("global_budget_configured"):
    print("", file=sys.stderr)
    print(
        "[WARNING] trial_global_control total/daily budget is currently 0. "
        "Redeeming works, but chatting will return 402 until you run:",
        file=sys.stderr,
    )
    print(
        f"  {compose_hint} exec backend "
        "otakuneko-trial-admin set-budget --total-cny 100 --daily-cny 20",
        file=sys.stderr,
    )
PY
