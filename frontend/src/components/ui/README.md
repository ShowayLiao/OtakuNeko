# components/ui — F1 跨域表现层公共组件

本目录只放**跨域复用、纯表现**的组件：不读取 store、不发网络请求、不判断权限，
只通过 props 接收数据与状态。领域页面的包装组件（标签映射、testId、业务语义）
保留在各自 feature 目录，避免表现层反过来依赖业务模块。

## 现有组件

| 组件 | 文件 | 用途 | 消费者 |
| --- | --- | --- | --- |
| `FieldLabel` / `FieldError` | `FormField.tsx` | 轻量表单的标签与校验错误行 | `features/Integrations/AddMcpPage.tsx`、`ExternalMcpDetailPage.tsx` |
| `MetaTag` / `MetaRow` / `InlineMetaRow` | `MetaList.tsx` | 详情页元信息标签、标签/值行 | `AddMcpPage.tsx`、`ExternalMcpDetailPage.tsx`、`McpDetailPage.tsx`、`IntegrationsListPage.tsx`、`DataSourceDetailPage.tsx` |
| `ServerIcon` | `ServerIcon.tsx` | MCP 服务图标（icon 回退到内置/第三方图标） | `IntegrationsListPage.tsx`、`McpDetailPage.tsx` |
| `StatusTag` | `StatusTag.tsx` | 中性/状态标签的统一外观（tone 由调用方映射） | `IntegrationsListPage.tsx`、`McpDetailPage.tsx` |
| `EmptyState` | `EmptyState.tsx` | `line`（列表区块）与 `compact`（设置页）两种空状态 | `features/AIConsole/ConsolePage.tsx`（`ConsoleEmptyHint`）、`features/Settings/components/SettingsPrimitives.tsx`（`CompactEmptyState`） |

## 约束

- **只建目录/重导出不算交付**：新增组件必须在 ≥2 个域的真实调用处替换本地实现，
  并删除被替换的本地定义；旧导出面（如 `ConsoleEmptyHint`、`CompactEmptyState`）
  通过原文件转调或 re-export 保持兼容。
- 颜色/圆角/间距/动效优先引用 `app/design-tokens.css` 的 `--ds-*`；
  AntD 组件的 `theme.useToken()` 只用于其算法生成的语义色。
- 不引入新的运行时依赖；不复制领域文案表（`MCP_*_LABELS` 等留在 feature 内）。
- 视觉上与迁移前保持一致；确需调整时在提交说明中列出对应用户可见变化。
