# Archive 下载重定向到 GitHub release CDN 的可信主机修复报告（2026-11-30）

## 范围

修复数据源页「下载」在跟随 GitHub release 资产 302 重定向时被可信主机校验拒绝、job 以
`error_code=invalid_request` 失败的问题。仅扩展 Archive 下载的默认可信主机列表，并补充
回归测试与运行手册说明；不改变安装、索引构建、激活与卸载语义。未提交 Git commit。

## 问题

- 现象：`bangumi.archive` 数据源详情页状态「未就绪」，点击「下载」后任务进度显示
  「失败 / failed / 请求参数不合法，请检查后重试。」。
- 证据：运行库 `.local/browser-agent-data/business.sqlite3` 的 `business_jobs` 行
  `job_id=eca04954-e075-4408-8389-6a60a66ca3cb`（`job_kind=catalog.dataset.install`，
  `provider=bangumi`）`status=failed`、`phase=failed`、`error_code=invalid_request`、
  `progress_json={"bytes":0,"phase":"download"}`（2026-11-30T08:16:51.9Z 创建，
  08:16:54.5Z 失败）；其 payload 已通过官方清单发现
  `dump-2026-11-24.210413Z.zip`（size 461612891，
  sha256 `e42c5d06186db4f793f3aab098400772310eed16add70f2191b407af75255d3f`）。
  `catalog_datasets` 无行，`catalog-archive` 下只有空 `.jobs` 目录——失败发生在下载阶段、
  尚未落任何数据集。
- 根因：GitHub release 资产 URL（`github.com/bangumi/Archive/releases/download/...`）现
  返回 302，跳转到 `https://release-assets.githubusercontent.com/github-production-release-asset/...`。
  `ArchiveDatasetService._download` 每跳重定向都重新调用 `_validate_archive_url`，而
  `DEFAULT_TRUSTED_HOSTS` / `DEFAULT_ARCHIVE_TRUSTED_HOSTS` 都没有该 CDN 域，于是抛出
  `ServiceError("invalid_request")`。前端把 `invalid_request` 统一映射为「请求参数不合法」，
  文案因此误导。

## 修复

| 编号 | 发现 | 修复 |
| --- | --- | --- |
| P1-1 | 服务层默认可信主机缺 GitHub release CDN 域，重定向被拒 | `archive_datasets.DEFAULT_TRUSTED_HOSTS` 增加 `release-assets.githubusercontent.com`，并注明用于跟随 GitHub release 资产 302（该常量同时供 `provider_settings` 的 `bangumi.archive.archive_url` 校验使用） |
| P1-2 | 后端配置层默认可信主机缺同一域（`build_services` 实际传给服务） | `otakuneko_backend.config.DEFAULT_ARCHIVE_TRUSTED_HOSTS` 同步增加该域，并注明 `OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS` 为整体覆盖语义 |
| 测试-1 | 默认集合无回归覆盖 | 新增 `tests/backend/unit/test_archive_trusted_hosts.py`：断言两份默认集合都含该域，且 `BackendConfig.from_env()`（sqlite + 未设置覆盖变量）默认信任该域 |
| 测试-2 | 下载器跟随受信 CDN 重定向无集成覆盖 | `test_archive_datasets.py` 新增 `test_install_follows_github_release_asset_redirect_to_trusted_cdn`：发布清单 → GitHub 302 → CDN 200 → 索引构建 → 激活，断言 job succeeded、`checksum_verified=True`、`checksum_source=release_manifest`、实际请求过 CDN 域 |
| 测试-3 | settings 校验器未覆盖 release 资产 URL | `test_provider_settings.py` 增加断言：`BANGUMI_ARCHIVE_SCHEMA` 接受 CDN 域用户配置 |
| 文档 | runbook 默认主机列表过时 | `docs/runbooks/catalog.md` §9.5 默认可信主机补该域并说明覆盖语义 |

## 修改文件

- `backend/src/otakuneko_backend/config.py`
- `backend/src/otakuneko_services/archive_datasets.py`
- `backend/tests/backend/unit/test_archive_trusted_hosts.py`（新增）
- `backend/tests/backend/unit/test_provider_settings.py`
- `backend/tests/backend/integration/test_archive_datasets.py`
- `docs/runbooks/catalog.md`

## 验证（均在 `backend/` 下，`uv run --locked`，`UV_CACHE_DIR=.artifacts\uv-cache`，`NO_PROXY`/`no_proxy` 置空）

| 命令 | 结果 |
| --- | --- |
| `uv sync --locked` | PASS（exit 0） |
| `python -c "import sys; print(sys.executable)"` | `backend\.venv\Scripts\python.exe`（exit 0） |
| `python -m ruff check src tests` | PASS（`All checks passed!`，exit 0） |
| `python -m mypy --no-incremental src` | FAIL（exit 1，338 files，23 errors / 9 files，均为既有错误；`archive_datasets.py` 的 1344/1357 两处 `no-any-return` 位于未改动的 `_stage_dataset` 返回值，`config.py` 无错误） |
| `pytest tests/backend/unit/test_archive_trusted_hosts.py tests/backend/unit/test_provider_settings.py tests/backend/integration/test_archive_datasets.py -q` | PASS（52 passed，exit 0） |
| `pytest tests/backend/integration/test_provider_management.py tests/backend/integration/test_source_settings_management.py tests/backend/integration/test_offline_catalog_loop.py -q` | PASS（26 passed，exit 0） |

环境提示：pytest 出现 `PytestCacheWarning: could not create cache path ...\.pytest_cache\v\cache`
（WinError 5，既有沙盒权限现象，与本次改动无关）；未清理 `NO_PROXY` 时 httpx 会因 `[::1]`
解析非法端口失败，本次运行前已置空。

## 已知风险与限制

- 默认集合在进程启动时读取：已运行的后端需重启才会使用新的默认主机集合（未显式设置
  `OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS` 时）。本次未重启本地服务、未触发真实下载。
- `OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS` 仍是整体覆盖：显式设置时必须自行包含全部
  5 个域，否则可能继续拒绝下载。
- 同类风险仍在：GitHub 若再次更换 CDN 域，下载仍会以 `invalid_request` 失败；该错误码对
  「重定向到未受信主机」不够精确，前端仍显示「请求参数不合法」，本次为最小改动未改错误码
  与前端文案。可选后续：为拒绝重定向引入独立 `error_code` 并在前端给出针对性提示。
- 未做真实网络下载验证（遵守离线测试约束）；验证仅覆盖 MockTransport 模拟的重定向链路。
