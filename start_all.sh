#!/usr/bin/env bash
# OtakuNeko 本地启动器：裸机 / Docker Compose 双模式
# Windows 请双击 start_all.bat；macOS / Linux / Git Bash 使用本脚本。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
BACKEND_DIR="$ROOT/backend"
FRONTEND_DIR="$ROOT/frontend"
STATE_DIR="$ROOT/.local/browser-agent-data"
LOG_DIR="$ROOT/.local/logs"

INTERACTIVE=0
MODE="${1:-}"

print_banner() {
    echo "============================================================"
    echo "  OtakuNeko 本地启动器（裸机 / Docker 双模式）"
    echo "============================================================"
}

menu() {
    INTERACTIVE=1
    print_banner
    echo "  1. 裸机启动（后端 + 前端本机进程，推荐）"
    echo "  2. Docker Compose 启动（HTTPS）"
    echo "  3. 停止 Docker 服务"
    echo "  4. 环境检查（不启动服务）"
    echo "  5. 退出"
    echo "============================================================"
    while true; do
        read -r -p "请选择 [1-5]: " choice || return 1
        case "$choice" in
            1) MODE="local"; return 0 ;;
            2) MODE="docker"; return 0 ;;
            3) MODE="stop"; return 0 ;;
            4) MODE="check"; return 0 ;;
            5) return 1 ;;
            *) echo "  请输入 1-5。" ;;
        esac
    done
}

pause_if_interactive() {
    if [ "$INTERACTIVE" -eq 1 ]; then
        echo
        read -r -p "按 Enter 键关闭此窗口（服务在后台继续运行）..." _ || true
    fi
}

abspath() {
    case "$1" in
        /*) printf '%s' "$1" ;;
        *) printf '%s/%s' "$ROOT" "${1#./}" ;;
    esac
}

gen_hex() {
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 32
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import secrets; print(secrets.token_hex(32))'
    else
        return 1
    fi
}

ensure_env_file() {
    if [ -f "$ROOT/.env.local" ]; then
        return 0
    fi
    if [ ! -f "$ROOT/.env.local.example" ]; then
        echo "[错误] 缺少 .env.local.example，无法生成本机配置。"
        return 1
    fi
    echo
    echo "[准备] 首次运行：从 .env.local.example 创建 .env.local 并生成随机密钥..."
    local s1 s2 s3
    s1="$(gen_hex)" || { echo "[错误] 需要 openssl 或 python3 生成随机密钥。"; return 1; }
    s2="$(gen_hex)" || { echo "[错误] 需要 openssl 或 python3 生成随机密钥。"; return 1; }
    s3="$(gen_hex)" || { echo "[错误] 需要 openssl 或 python3 生成随机密钥。"; return 1; }
    awk -v a="$s1" -v b="$s2" -v c="$s3" '
        {
            sub(/\r$/, "")
            if ($0 == "OTAKUNEKO_LOCAL_SETUP_SECRET=") { print "OTAKUNEKO_LOCAL_SETUP_SECRET=" a; next }
            if ($0 == "OTAKUNEKO_HTTP_CURSOR_SECRET=") { print "OTAKUNEKO_HTTP_CURSOR_SECRET=" b; next }
            if ($0 == "OTAKUNEKO_FRONTEND_PROXY_SECRET=") { print "OTAKUNEKO_FRONTEND_PROXY_SECRET=" c; next }
            print
        }
    ' "$ROOT/.env.local.example" > "$ROOT/.env.local"
    echo "[准备] 已创建 .env.local。"
}

parse_env() {
    local key value
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        case "$key" in \#*) continue ;; esac
        value="${value%$'\r'}"
        export "$key=$value"
    done < "$ROOT/.env.local"
    OTAKUNEKO_FRONTEND_PORT="${OTAKUNEKO_FRONTEND_PORT:-3000}"
    export OTAKUNEKO_FRONTEND_PORT
}

validate_settings() {
    if [ -z "${OTAKUNEKO_LOCAL_SETUP_SECRET:-}" ]; then
        echo "[错误] .env.local 缺少 OTAKUNEKO_LOCAL_SETUP_SECRET。可删除 .env.local 让脚本重新生成。"
        return 1
    fi
    if [ -z "${OTAKUNEKO_HTTP_CURSOR_SECRET:-}" ]; then
        echo "[错误] .env.local 缺少 OTAKUNEKO_HTTP_CURSOR_SECRET（至少 32 字节）。可删除 .env.local 让脚本重新生成。"
        return 1
    fi
    if [ -z "${OTAKUNEKO_FRONTEND_PROXY_SECRET:-}" ]; then
        echo "[错误] .env.local 缺少 OTAKUNEKO_FRONTEND_PROXY_SECRET（至少 32 字节）。可删除 .env.local 让脚本重新生成。"
        return 1
    fi
}

ensure_tls() {
    local cert key
    cert="$(abspath "${OTAKUNEKO_FRONTEND_TLS_CERTFILE:-./.local/tls/localhost.pem}")"
    key="$(abspath "${OTAKUNEKO_FRONTEND_TLS_KEYFILE:-./.local/tls/localhost-key.pem}")"
    export OTAKUNEKO_FRONTEND_TLS_CERTFILE="$cert"
    export OTAKUNEKO_FRONTEND_TLS_KEYFILE="$key"
    if [ -f "$cert" ] && [ -f "$key" ]; then
        return 0
    fi
    echo
    echo "[准备] 未找到本地 HTTPS 证书。聊天必须通过 HTTPS，开始生成..."
    if ! command -v mkcert >/dev/null 2>&1; then
        echo "[错误] 未找到 mkcert。请先安装并信任本地 CA："
        echo "        macOS:  brew install mkcert nss && mkcert -install"
        echo "        Linux:  https://github.com/FiloSottile/mkcert#linux"
        echo "        然后重新运行本脚本。"
        return 1
    fi
    mkdir -p "$ROOT/.local/tls"
    mkcert -install
    mkcert -cert-file "$ROOT/.local/tls/localhost.pem" -key-file "$ROOT/.local/tls/localhost-key.pem" localhost
    export OTAKUNEKO_FRONTEND_TLS_CERTFILE="$ROOT/.local/tls/localhost.pem"
    export OTAKUNEKO_FRONTEND_TLS_KEYFILE="$ROOT/.local/tls/localhost-key.pem"
}

preflight() {
    ensure_env_file
    parse_env
    validate_settings
    ensure_tls
}

open_url() {
    case "$(uname -s)" in
        Darwin) open "$1" ;;
        Linux) xdg-open "$1" >/dev/null 2>&1 || true ;;
        MINGW*|MSYS*|CYGWIN*) cmd.exe //c start "" "$1" >/dev/null 2>&1 || true ;;
        *) echo "  请手动打开: $1" ;;
    esac
}

report_tool() {
    if command -v "$1" >/dev/null 2>&1; then
        echo "  [OK]   $1"
    else
        echo "  [缺失] $1"
    fi
}

run_local() {
    preflight
    for tool in uv node pnpm; do
        if ! command -v "$tool" >/dev/null 2>&1; then
            echo "[错误] 未找到 $tool。请先安装后重试。"
            exit 1
        fi
    done
    if ! command -v curl >/dev/null 2>&1; then
        echo "[警告] 未找到 curl，健康检查与自动打开浏览器将不可用。"
    fi

    echo
    echo "[1/4] 同步后端依赖（uv sync --locked）..."
    ( cd "$BACKEND_DIR" && uv sync --locked )
    echo "[2/4] 安装前端依赖（pnpm install --frozen-lockfile）..."
    ( cd "$FRONTEND_DIR" && pnpm install --frozen-lockfile )

    mkdir -p "$STATE_DIR" "$LOG_DIR"

    export OTAKUNEKO_SQLITE_PATH="$STATE_DIR/business.sqlite3"
    export OTAKUNEKO_DB_BACKEND=sqlite
    export OTAKUNEKO_HTTP_HOST=127.0.0.1
    # 与 start_all.ps1、BackendConfig 默认端口保持一致（18000）。
    export OTAKUNEKO_HTTP_PORT=18000
    export OTAKUNEKO_PUBLIC_ORIGIN="https://localhost:$OTAKUNEKO_FRONTEND_PORT"
    export OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY=true
    export OTAKUNEKO_ALLOW_REMOTE_REGISTRATION=false
    export OTAKUNEKO_BANGUMI_ENABLED=false
    export API_PROXY_URL=http://127.0.0.1:18000
    export NODE_ENV=development
    export OTAKUNEKO_DEV_RELOAD="${OTAKUNEKO_DEV_RELOAD:-1}"
    if [ "$OTAKUNEKO_DEV_RELOAD" = "1" ]; then
        echo "[信息] 后端会在 backend/src 下的 Python 文件修改后自动重载。"
    fi

    local backend_log="$LOG_DIR/backend.log"
    echo "[3/4] 启动后端（日志: $backend_log）..."
    (
        cd "$BACKEND_DIR"
        export PYTHONPATH=src
        exec uv run --locked python -m otakuneko_backend.http_api
    ) >"$backend_log" 2>&1 &
    BACKEND_PID=$!
    cleanup() {
        if kill -0 "$BACKEND_PID" 2>/dev/null; then
            kill "$BACKEND_PID" 2>/dev/null || true
            wait "$BACKEND_PID" 2>/dev/null || true
        fi
    }
    trap cleanup EXIT INT TERM

    echo "[等待] 后端健康检查 http://127.0.0.1:18000/healthz ..."
    local ready=0
    for _ in $(seq 1 60); do
        if curl -fsS -H "Host: localhost:$OTAKUNEKO_FRONTEND_PORT" http://127.0.0.1:18000/healthz -o /dev/null 2>/dev/null; then
            ready=1
            break
        fi
        sleep 1
    done
    if [ "$ready" -eq 1 ]; then
        echo "[OK] 后端已就绪。"
    else
        echo "[警告] 后端 60 秒内未就绪，最近日志如下："
        tail -n 40 "$backend_log" 2>/dev/null || true
    fi

    # 前端首次编译较慢，后台等待可访问后再打开浏览器
    (
        for _ in $(seq 1 180); do
            if curl -kfsS "https://localhost:$OTAKUNEKO_FRONTEND_PORT/" -o /dev/null 2>/dev/null; then
                open_url "https://localhost:$OTAKUNEKO_FRONTEND_PORT"
                exit 0
            fi
            sleep 1
        done
        echo "[警告] 180 秒内前端未就绪，请手动访问 https://localhost:$OTAKUNEKO_FRONTEND_PORT"
    ) &

    echo
    echo "============================================================"
    echo "  启动完成"
    echo "  前端: https://localhost:$OTAKUNEKO_FRONTEND_PORT  （必须用 localhost）"
    echo "  后端: http://127.0.0.1:18000/healthz"
    echo "  停止: 在本窗口按 Ctrl+C（会同时停止后端）"
    echo "============================================================"
    echo "  首次使用：在登录窗口初始化本地账户，显示名 + .env.local 中的"
    echo "  OTAKUNEKO_LOCAL_SETUP_SECRET；然后在设置页输入模型 API Key"
    echo "  （Key 只保存在当前页面内存，刷新后需重输）。"
    echo "============================================================"
    echo

    ( cd "$FRONTEND_DIR" && exec pnpm dev --hostname 127.0.0.1 --port "$OTAKUNEKO_FRONTEND_PORT" )
}

run_docker() {
    preflight
    if ! command -v docker >/dev/null 2>&1; then
        echo "[错误] 未找到 docker。请安装并启动 Docker Desktop 后重试。"
        exit 1
    fi
    if ! docker info >/dev/null 2>&1; then
        echo "[错误] Docker Engine 未运行。请启动 Docker Desktop，等待其就绪后重试。"
        exit 1
    fi
    if ! docker compose version >/dev/null 2>&1; then
        echo "[错误] 需要 Docker Compose v2（docker compose 子命令）。"
        exit 1
    fi

    echo
    echo "[1/3] 构建并启动容器（首次构建可能需要几分钟）..."
    docker compose --env-file "$ROOT/.env.local" -f "$ROOT/compose.local.yml" up -d --build

    echo "[2/3] 等待前端 HTTPS 就绪..."
    local ready=0
    for _ in $(seq 1 180); do
        if curl -kfsS "https://localhost:$OTAKUNEKO_FRONTEND_PORT/" -o /dev/null 2>/dev/null; then
            ready=1
            break
        fi
        sleep 1
    done
    if [ "$ready" -eq 1 ]; then
        echo "[OK] 服务已就绪，正在打开浏览器..."
        open_url "https://localhost:$OTAKUNEKO_FRONTEND_PORT"
    else
        echo "[警告] 180 秒内前端未就绪。请运行以下命令查看状态和日志："
        echo "       docker compose --env-file .env.local -f compose.local.yml ps"
        echo "       docker compose --env-file .env.local -f compose.local.yml logs --tail 100 backend frontend"
    fi

    echo
    echo "============================================================"
    echo "  Docker Compose 启动完成"
    echo "  前端: https://localhost:$OTAKUNEKO_FRONTEND_PORT  （必须用 localhost）"
    echo "  数据: 命名卷 otakuneko-local_business-data（down 不删除）"
    echo "============================================================"
    echo "  查看日志: docker compose --env-file .env.local -f compose.local.yml logs -f --tail 100"
    echo "  停止服务: ./start_all.sh stop"
    echo "============================================================"
}

run_stop() {
    if [ ! -f "$ROOT/.env.local" ]; then
        echo "[提示] 未找到 .env.local，说明尚未通过本脚本启动过 Docker 服务。"
        echo "       裸机模式请在运行启动器的终端按 Ctrl+C。"
        return 0
    fi
    if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
        echo "[提示] Docker 未运行，无需停止 Compose 服务。"
        return 0
    fi
    docker compose --env-file "$ROOT/.env.local" -f "$ROOT/compose.local.yml" down
    echo "[OK] Docker Compose 服务已停止（数据卷保留，可再次启动）。"
}

run_check() {
    echo
    echo "[检查] 仅做环境预检，不会启动服务。"
    ensure_env_file
    parse_env

    echo
    echo "  --- 工具 ---"
    for tool in uv node pnpm mkcert curl docker; do
        report_tool "$tool"
    done

    echo
    echo "  --- 配置 (.env.local) ---"
    if [ -n "${OTAKUNEKO_LOCAL_SETUP_SECRET:-}" ]; then
        echo "  [OK]   OTAKUNEKO_LOCAL_SETUP_SECRET"
    else
        echo "  [缺失] OTAKUNEKO_LOCAL_SETUP_SECRET"
    fi
    if [ -n "${OTAKUNEKO_HTTP_CURSOR_SECRET:-}" ]; then
        echo "  [OK]   OTAKUNEKO_HTTP_CURSOR_SECRET"
    else
        echo "  [缺失] OTAKUNEKO_HTTP_CURSOR_SECRET"
    fi
    if [ -n "${OTAKUNEKO_FRONTEND_PROXY_SECRET:-}" ]; then
        echo "  [OK]   OTAKUNEKO_FRONTEND_PROXY_SECRET"
    else
        echo "  [缺失] OTAKUNEKO_FRONTEND_PROXY_SECRET"
    fi
    echo "  [提示] 聊天模型与 API Key 在网页「API管理」中配置，保存在当前浏览器"

    echo
    echo "  --- 文件 ---"
    local cert key
    cert="$(abspath "${OTAKUNEKO_FRONTEND_TLS_CERTFILE:-./.local/tls/localhost.pem}")"
    key="$(abspath "${OTAKUNEKO_FRONTEND_TLS_KEYFILE:-./.local/tls/localhost-key.pem}")"
    if [ -f "$cert" ]; then
        echo "  [OK]   TLS 证书: $cert"
    else
        echo "  [缺失] TLS 证书（裸机/Docker 都将自动尝试用 mkcert 生成）"
    fi
    if [ -f "$key" ]; then
        echo "  [OK]   TLS 私钥"
    else
        echo "  [缺失] TLS 私钥"
    fi
    if [ -x "$BACKEND_DIR/.venv/bin/python" ] || [ -x "$BACKEND_DIR/.venv/Scripts/python.exe" ]; then
        echo "  [OK]   后端虚拟环境 backend/.venv"
    else
        echo "  [提示] 后端虚拟环境不存在，裸机启动时会自动 uv sync"
    fi
    if [ -d "$FRONTEND_DIR/node_modules" ]; then
        echo "  [OK]   前端依赖 node_modules"
    else
        echo "  [提示] 前端依赖未安装，裸机启动时会自动 pnpm install"
    fi

    echo
    echo "  --- Docker ---"
    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
        echo "  [OK]   Docker Engine 运行中"
    else
        echo "  [提示] Docker Engine 未运行（仅影响 Docker 模式）"
    fi
    if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
        echo "  [OK]   Docker Compose v2"
    else
        echo "  [提示] Docker Compose v2 不可用"
    fi
}

usage() {
    echo "用法: ./start_all.sh [local|docker|stop|check]"
    echo
    echo "  local   裸机启动：后端和前端本机进程，访问 https://localhost:<端口>"
    echo "  docker  Docker Compose 启动"
    echo "  stop    停止 Docker Compose 服务（保留数据卷）"
    echo "  check   只检查本机环境，不启动服务"
    echo
    echo "  不带参数运行会显示菜单。Windows 请双击 start_all.bat。"
    echo
}

main() {
    if [ -z "$MODE" ]; then
        if ! menu; then
            exit 0
        fi
    fi
    case "$MODE" in
        local) run_local ;;
        docker) run_docker ;;
        stop) run_stop ;;
        check) run_check ;;
        help|--help|-h) usage ;;
        *)
            echo "[错误] 未知模式: $MODE"
            echo
            usage
            exit 1
            ;;
    esac
}

main "$@"
pause_if_interactive
