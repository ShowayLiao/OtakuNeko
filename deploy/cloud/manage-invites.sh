#!/usr/bin/env bash
# OtakuNeko interactive trial invite manager (Linux / macOS / SSH server).
#
# Usage:
#   bash deploy/cloud/manage-invites.sh              # defaults to .env.cloud if present, else .env.cloud-local
#   bash deploy/cloud/manage-invites.sh --preview    # force local cloud-preview (.env.cloud-local)
#   bash deploy/cloud/manage-invites.sh --production # force production (.env.cloud)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "[错误] 需要 python3（可通过 PYTHON_BIN 覆盖）。" >&2
    exit 2
fi

TARGET=""
PROJECT_NAME=""
while [ $# -gt 0 ]; do
    case "$1" in
        --preview) TARGET="preview"; shift ;;
        --production) TARGET="production"; shift ;;
        --project-name) PROJECT_NAME="${2:?missing value for --project-name}"; shift 2 ;;
        -h|--help)
            echo "Usage: bash deploy/cloud/manage-invites.sh [--preview|--production] [--project-name NAME]"
            exit 0
            ;;
        *) echo "Unknown argument: $1" >&2; exit 2 ;;
    esac
done

if [ -z "$TARGET" ]; then
    if [ -f "$ROOT/.env.cloud" ]; then
        TARGET="production"
    else
        TARGET="preview"
    fi
fi

compose_args() {
    if [ "$TARGET" = "production" ]; then
        ENV_FILE="$ROOT/.env.cloud"
        COMPOSE_CMD=(docker compose --env-file "$ENV_FILE" -f "$ROOT/compose.cloud.yml")
    else
        ENV_FILE="$ROOT/.env.cloud-local"
        COMPOSE_CMD=(docker compose --env-file "$ENV_FILE" -f "$ROOT/compose.cloud.yml" -f "$ROOT/compose.cloud-preview.yml")
    fi
    if [ -n "$PROJECT_NAME" ]; then
        COMPOSE_CMD+=(-p "$PROJECT_NAME")
    fi
}

read_env_val() {
    "$PYTHON_BIN" - "$1" "$2" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
key = sys.argv[2]
if not path.is_file():
    sys.exit(0)
for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in line:
        continue
    k, _, v = line.partition("=")
    if k.strip() != key:
        continue
    v = v.strip()
    if len(v) >= 2 and ((v[0] == "'" and v[-1] == "'") or (v[0] == '"' and v[-1] == '"')):
        v = v[1:-1]
    print(v)
    break
PY
}

set_env_val_atomic() {
    "$PYTHON_BIN" - "$1" "$2" "$3" <<'PY'
import os
import stat
import sys
from pathlib import Path

path = Path(sys.argv[1])
key = sys.argv[2]
val = sys.argv[3]
lines = path.read_text(encoding="utf-8").splitlines()
out = []
found = False
for line in lines:
    stripped = line.strip()
    if not found and stripped and not stripped.startswith("#") and "=" in line:
        k, _, _ = line.partition("=")
        if k.strip() == key:
            out.append(f"{key}={val}")
            found = True
            continue
    out.append(line)
if not found:
    out.append(f"{key}={val}")
tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
os.replace(tmp, path)
PY
}

mask_key() {
    local v="$1"
    if [ -z "$v" ]; then
        echo "未配置"
    elif [[ "$v" == REPLACE_WITH_* ]]; then
        echo "未替换占位符"
    elif [[ "$v" == sk-otakuneko-preview-placeholder-* ]]; then
        echo "本地占位假 Key"
    elif [ "${#v}" -le 8 ]; then
        echo "已配置（长度 ${#v}）"
    else
        echo "已配置（${v:0:3}****${v: -4}，长度 ${#v}）"
    fi
}

backend_running() {
    [ -f "$ENV_FILE" ] || return 1
    local cid
    cid="$("${COMPOSE_CMD[@]}" ps -q backend 2>/dev/null || true)"
    [ -n "$cid" ]
}

reload_backend() {
    echo "[信息] 正在重载 backend 及 4 个 MCP sidecar..."
    "${COMPOSE_CMD[@]}" up -d --no-build --no-deps --wait --wait-timeout 180 \
        backend mcp-media mcp-bangumi mcp-tmdb mcp-personal
    echo "[OK] backend 与 MCP sidecar 已重载。"
}

prompt_default() {
    local label="$1" def="$2" input
    read -r -p "${label} [默认 ${def}]: " input
    if [ -z "$input" ]; then
        printf '%s' "$def"
    else
        printf '%s' "$input"
    fi
}

while true; do
    compose_args
    echo ""
    echo "================================================================"
    echo "  OtakuNeko 体验邀请码交互式管理台 ($TARGET: $(basename "$ENV_FILE"))"
    echo "================================================================"
    if [ -f "$ENV_FILE" ]; then
        cur_key="$(read_env_val "$ENV_FILE" "OTAKUNEKO_TRIAL_MODEL_API_KEY")"
        echo "  模型 Key: $(mask_key "$cur_key")"
        if backend_running; then
            echo "  容器状态: backend 运行中"
            report_json="$("${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin report 2>/dev/null || true)"
            if [ -n "$report_json" ]; then
                "$PYTHON_BIN" - "$report_json" <<'PY'
import json, sys
from decimal import Decimal
data = json.loads(sys.argv[1])
def fmt(m):
    return f"¥{(Decimal(int(m)) / Decimal(1_000_000)).normalize():f}".rstrip("0").rstrip(".") if m else "¥0"
status = "已暂停 (PAUSED)" if data.get("paused") else "正常开放"
print(f"  通道状态: {status} | 短码已发 {data.get('issued_short_codes', 0)} / 累计兑换 {data.get('redemptions', 0)} / 作废规则 {data.get('revoked_codes', 0)}")
print(f"  全站预算: 总额 {fmt(data['total_budget_micro'])}（已用 {fmt(data['total_spent_micro'])} / 冻结 {fmt(data['total_reserved_micro'])}） | 今日 {fmt(data['daily_budget_micro'])}（已用 {fmt(data['daily_spent_micro'])}）")
PY
            fi
        else
            echo "  容器状态: backend 未运行"
        fi
    else
        echo "  [提示] 未找到 $ENV_FILE"
    fi

    echo ""
    echo "  1. 签发体验短码（NEKO-XXXX-XXXX，自动生成批次与 0600 CSV 清单）"
    echo "  2. 配置 / 更换体验模型 API Key（隐藏输入，自动重载后端）"
    echo "  3. 设置全站总预算与每日预算（元）"
    echo "  4. 查看批次明细（已发 / 已兑 / 作废 / 过期 / 剩余）"
    echo "  5. 作废邀请码（单码或整批）"
    echo "  6. 紧急暂停 / 恢复体验通道"
    echo "  7. 封禁邀请码关联账号"
    echo "  8. 切换目标环境（preview / production）"
    echo "  0. 退出"
    echo "----------------------------------------------------------------"
    read -r -p "请输入数字 [0-8]: " choice

    case "$choice" in
        1)
            def_ch="beta"
            [ "$TARGET" = "preview" ] && def_ch="preview"
            ch="$(prompt_default '发放渠道名（如 wx / discord / preview）' "$def_ch")"
            cnt="$(prompt_default '生成数量' '5')"
            cny="$(prompt_default '单码额度（元）' '2')"
            days="$(prompt_default '有效天数（0=永不过期）' '30')"
            prof="$(prompt_default '模型档位 profile' 'deepseek_chat')"
            extra=()
            [ "$TARGET" = "preview" ] && extra+=(--override-file "$ROOT/compose.cloud-preview.yml")
            [ -n "$PROJECT_NAME" ] && extra+=(--project-name "$PROJECT_NAME")
            bash "$ROOT/deploy/cloud/issue-invites.sh" \
                --env-file "$ENV_FILE" \
                --compose-file "$ROOT/compose.cloud.yml" \
                "${extra[@]}" \
                --channel "$ch" --count "$cnt" --budget-cny "$cny" \
                --profile "$prof" --expires-days "$days"
            ;;
        2)
            read -r -s -p "请输入新的 OTAKUNEKO_TRIAL_MODEL_API_KEY（隐藏不回显，回车取消）: " new_key
            echo ""
            if [ -n "$new_key" ]; then
                set_env_val_atomic "$ENV_FILE" "OTAKUNEKO_TRIAL_MODEL_API_KEY" "$new_key"
                echo "[OK] 已更新 $(basename "$ENV_FILE")（$(mask_key "$new_key")）。"
                if backend_running; then
                    reload="$(prompt_default '立即重载 backend 使新 Key 生效？(y/n)' 'y')"
                    if [ "$reload" = "y" ] || [ "$reload" = "Y" ]; then
                        reload_backend
                    fi
                fi
            fi
            ;;
        3)
            tot="$(prompt_default '全站总预算（元）' '100')"
            day="$(prompt_default '全站每日预算（元）' '20')"
            "${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin set-budget --total-cny "$tot" --daily-cny "$day"
            ;;
        4)
            "${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin batches
            ;;
        5)
            read -r -p "按单码作废请输入 1，按整批作废请输入 2: " sub
            reason="$(prompt_default '作废原因' 'manual revoke')"
            if [ "$sub" = "1" ]; then
                read -r -p "输入 code_id: " cid
                [ -n "$cid" ] && "${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin revoke --code-id "$cid" --reason "$reason"
            elif [ "$sub" = "2" ]; then
                read -r -p "输入 batch: " bid
                [ -n "$bid" ] && "${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin revoke --batch "$bid" --reason "$reason"
            fi
            ;;
        6)
            read -r -p "暂停请输入 pause，恢复请输入 resume: " act
            if [ "$act" = "pause" ] || [ "$act" = "resume" ]; then
                "${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin "$act"
            fi
            ;;
        7)
            read -r -p "输入要封禁的 code_id: " cid
            reason="$(prompt_default '封禁原因' 'abuse')"
            [ -n "$cid" ] && "${COMPOSE_CMD[@]}" exec -T backend otakuneko-trial-admin ban --code-id "$cid" --reason "$reason"
            ;;
        8)
            if [ "$TARGET" = "preview" ]; then
                TARGET="production"
            else
                TARGET="preview"
            fi
            echo "[信息] 已切换目标环境为 $TARGET"
            ;;
        0)
            echo "[信息] 已退出。"
            exit 0
            ;;
        *)
            echo "[提示] 请输入 0 到 8。"
            ;;
    esac
    echo ""
    read -r -p "按 Enter 返回主菜单..." _
done
