#!/usr/bin/env bash
# Docker Compose 模式快捷入口：等价于 start_all.sh docker
set -euo pipefail
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/start_all.sh" docker
