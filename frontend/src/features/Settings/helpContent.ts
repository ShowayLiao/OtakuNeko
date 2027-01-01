/**
 * RFC-67 §8 共享帮助说明源（纯面向用户内容，按 `(topicId, deploymentMode?)` 索引）。
 *
 * 供以下三处唯一共享：
 * 1. 设置页问号帮助提示（`SettingsTopicHelpButton` / `SettingsHelpButton`）；
 * 2. 对话内设置卡片说明与费用提示（`ModelSettingsCard` 等）；
 * 3. 后续 `setup_help` 知识库与引导帮助编排。
 *
 * 硬约束：只包含面向用户的说明，绝不包含内部运维指令、环境变量、堆栈、日志或凭据示例。
 */

export const HELP_CONTENT_VERSION = "1.0" as const;

export type HelpDeploymentMode = "local_single_user" | "server_multi_user";

export const HELP_TOPIC_IDS = {
  APPEARANCE: "help.appearance",
  EXTERNAL_LINKS: "help.external_links",
  GENUI: "help.genui",
  MODELS: "help.models",
  MODELS_PROVIDER: "help.models_provider",
  MODELS_TRIAL: "help.models_trial",
  BANGUMI: "help.bangumi",
  TMDB: "help.tmdb",
  WEB_RETRIEVAL: "help.web_retrieval",
  MEMORY: "help.memory",
  STYLES: "help.styles",
  DATA_SOURCES: "help.data_sources",
  INTEGRATIONS: "help.integrations",
  MCP: "help.mcp",
  ACCOUNT: "help.account",
  ACCOUNT_DELETE: "help.account_delete",
  LEGAL: "help.legal",
} as const;

export type HelpTopicId = (typeof HELP_TOPIC_IDS)[keyof typeof HELP_TOPIC_IDS];

export const ALL_HELP_TOPIC_IDS: readonly HelpTopicId[] = Object.values(HELP_TOPIC_IDS);

export interface HelpContentFields {
  title: string;
  purpose: string;
  required: string;
  whereToGet: string;
  howToFill: string;
  successCriteria: string;
  costAndQuota: string;
  failureGuidance: string;
  howToRevoke: string;
}

export interface HelpContentEntry extends HelpContentFields {
  topicId: HelpTopicId;
  version: typeof HELP_CONTENT_VERSION;
  deploymentMode: HelpDeploymentMode | "all";
}

export const HELP_FIELD_LABELS: Readonly<Record<keyof HelpContentFields, string>> = {
  title: "主题",
  purpose: "用途说明",
  required: "是否必填",
  whereToGet: "在哪里获取",
  howToFill: "如何填写",
  successCriteria: "生效与成功标准",
  costAndQuota: "费用与额度说明",
  failureGuidance: "失败排查建议",
  howToRevoke: "如何关闭或撤销",
};

interface HelpTopicDefinition {
  base: HelpContentFields;
  overrides?: Partial<Record<HelpDeploymentMode, Partial<HelpContentFields>>>;
}

const HELP_TOPIC_DEFINITIONS: Readonly<Record<HelpTopicId, HelpTopicDefinition>> = {
  [HELP_TOPIC_IDS.APPEARANCE]: {
    base: {
      title: "外观与主题颜色",
      purpose: "自定义应用的显示模式（浅色、深色或跟随系统）与主题强调色，提升阅读舒适度。",
      required: "可选；不修改时将使用系统默认外观。",
      whereToGet: "无需外部账号或密钥，直接在应用内选择即可。",
      howToFill: "在显示模式与预设主题色中选择偏好的样式；在对话卡片中需点击「确认应用」才会保存。",
      successCriteria: "界面主题与强调色切换为所选样式，刷新页面后仍保持一致。",
      costAndQuota: "完全免费，不消耗任何模型或外部服务额度。",
      failureGuidance: "若提示版本冲突或同步未确认，请刷新页面核对当前外观后再重新确认应用。",
      howToRevoke: "随时可在「设置 → 外观」重新切回浅色、跟随系统或默认主题色。",
    },
    overrides: {
      server_multi_user: {
        successCriteria: "界面切换为所选样式，并在登录后同步到当前云端账号，切换账号不会串色。",
      },
      local_single_user: {
        successCriteria: "界面切换为所选样式，并保存在当前本机配置中。",
      },
    },
  },

  [HELP_TOPIC_IDS.EXTERNAL_LINKS]: {
    base: {
      title: "外部链接",
      purpose: "配置作品海报与详情页中跳转到外部平台的快捷链接，仅做展示与浏览器跳转。",
      required: "可选；应用内置常用平台预设，也可按需新增自定义搜索或直达模板。",
      whereToGet: "无需外部账号、令牌或 API Key；填写目标网站的 HTTPS 地址模板即可。",
      howToFill: "点击右上角「新增」打开弹窗，填写名称、方式与 HTTPS 模板；可直接点击可用变量插入占位符，并在预览区确认生成效果。",
      successCriteria: "保存后平台立即出现在列表中，启用项可在对应作品海报与详情页点击跳转。",
      costAndQuota: "完全免费，不发起后台抓取，也不会授予助手任何网络或工具权限。",
      failureGuidance: "若无法保存，请检查模板是否以 https:// 开头、是否仅使用白名单变量且未将变量放入主机名位置。",
      howToRevoke: "随时可关闭开关停用任意平台、删除自定义平台，或点击「恢复默认」还原内置配置。",
    },
  },

  [HELP_TOPIC_IDS.GENUI]: {
    base: {
      title: "GenUI 显示偏好",
      purpose: "控制当前设备上富内容与交互卡片的展示模式、密度、配图、默认布局与动画效果。",
      required: "可选；默认已启用自动展示。",
      whereToGet: "无需外部账号或凭据，直接在页面内切换即可立即生效。",
      howToFill: "选择展示模式、卡片密度、是否显示图片、默认布局与卡片动画；关闭总开关后所有消息将按纯文本展示。",
      successCriteria: "当前生效值摘要同步更新，且刷新页面后偏好仍保留在本浏览器中。",
      costAndQuota: "完全免费；仅改变前端展示方式，不会修改服务端能力或模型调用计费。",
      failureGuidance: "若偏好未按预期保持，请确认浏览器未禁用本地存储；可随时点击「恢复默认」重置。",
      howToRevoke: "随时可关闭「启用 GenUI 富内容」或点击「恢复默认」还原初始显示设置。",
    },
  },

  [HELP_TOPIC_IDS.MODELS]: {
    base: {
      title: "模型管理",
      purpose: "接入用于对话与助手能力的 AI 模型服务，可配置个人服务商或使用官方体验通道。",
      required: "使用 AI 对话前需至少配置 1 个可用模型；也可暂不接入，继续手动浏览与管理收藏。",
      whereToGet: "点击「添加服务商」选择你使用的模型平台，或在云端体验通道输入有效邀请码。",
      howToFill: "个人模型需进入对应服务商详情页填写凭据并保存；体验模型直接在体验卡片内提交邀请码。",
      successCriteria: "服务商已启用（或体验通道已绑定）且连接测试通过，即可在聊天页选择对应模型对话。",
      costAndQuota: "个人模型费用由你的模型服务商账单承担；官方体验模型按体验额度正常计量扣减。",
      failureGuidance: "连接测试失败时，请先核对密钥、接口地址、余额及网络状态，再重新测试连接。",
      howToRevoke: "可随时在服务商详情页停用、清除密钥或移除配置；退出账号时会清理云端会话内的临时凭据。",
    },
    overrides: {
      local_single_user: {
        purpose: "接入用于对话与助手能力的 AI 模型服务商（支持主流云端接口与本地 Ollama）。",
        whereToGet: "点击「添加服务商」选择模型平台，或直接配置本机运行的 Ollama 服务。",
      },
      server_multi_user: {
        costAndQuota: "个人模型按你自己的服务商账单计费，仅保存在当前账号浏览器会话中；官方体验通道按绑定邀请码的体验额度正常计量。",
      },
    },
  },

  [HELP_TOPIC_IDS.MODELS_PROVIDER]: {
    base: {
      title: "个人模型服务商配置",
      purpose: "为单个 AI 服务商填写 API Key、接口地址与上下文参数，使对话功能可调用该服务商模型。",
      required: "云端模型平台必填有效 API Key；本机 Ollama 通常无需 API Key，但需确保本地服务已启动。",
      whereToGet: "前往所选模型服务商的官方控制台（API Keys 页面）创建专用密钥并复制。",
      howToFill: "在专用密码框中粘贴 API Key，按需核对 Base URL / Proxy URL 与 Token 上限，确认无误后点击「保存配置」。密钥仅限本人表单输入，不会回显，也不会进入对话上下文或日志。",
      successCriteria: "点击「保存配置」后最小连接测试返回「连接正常」。注意：基础响应测试通过仅说明对话接口连通，不代表已验证工具调用能力。",
      costAndQuota: "保存后或手动点击「检查连接」会发送一次极短测试请求，消耗极少个人模型费用；具体费率以对应服务商为准。",
      failureGuidance: "若提示 API Key 无效，请检查是否复制完整或密钥已过期；若提示模型不可用或网络失败，请核对 Endpoint、代理地址与账户余额。修改配置后旧测试结果会自动作废。",
      howToRevoke: "可点击「停用」暂停使用，或点击「清除密钥」「移除服务商配置」彻底清除已保存凭据。",
    },
    overrides: {
      server_multi_user: {
        howToFill: "在专用密码框中粘贴 API Key，按需核对接口地址并点击「保存配置」。云端模式下密钥按当前登录账号隔离保存在浏览器当前标签页会话中，绝不与其他账号共享，也不会进入对话上下文。",
      },
      local_single_user: {
        howToFill: "在专用密码框中粘贴 API Key（Ollama 可留空），核对接口地址后点击「保存配置」。配置仅保存在本机浏览器存储中，不会回显或进入对话上下文。",
      },
    },
  },

  [HELP_TOPIC_IDS.MODELS_TRIAL]: {
    base: {
      title: "官方体验模型（邀请码）",
      purpose: "无需自行申请 API Key，通过官方体验邀请码即可快速体验 AI 对话能力（锁定指定模型与服务端配置的思考档位）。",
      required: "可选；仅在使用官方体验通道时需要填写有效邀请码。",
      whereToGet: "向活动或服务运营方获取官方发放的体验邀请码（如 NEKO-XXXX-XXXX）。",
      howToFill: "在体验卡片输入框内粘贴邀请码并点击提交，系统将按顺序先校验绑定邀请码，再测试对应体验模型的真实响应。邀请码仅限本人表单输入，AI 无法代填。",
      successCriteria: "第一步绑定成功且第二步模型响应测试通过，卡片显示可用余额并可选为当前聊天模型。",
      costAndQuota: "每个账号限绑定 1 个体验邀请码。绑定后自动发起的首次最小响应测试与后续「重新测试连接」均走正常最小计量链路，会消耗极少体验额度，不绕过额度账本；额度耗尽或暂停后绝不会自动切换到你的个人密钥。",
      failureGuidance: "若第一步提示邀请码无效、已过期或已使用，不会发起模型请求，请核对邀请码；若第一步已绑定成功但第二步连接测试失败，绑定依然有效，请直接点击「重新测试连接」，切勿重复兑换。",
      howToRevoke: "如需改用个人模型，直接在模型选择器或模型管理页切换到个人服务商即可，体验额度不会自动扣费。",
    },
    overrides: {
      local_single_user: {
        purpose: "官方体验通道仅在托管云端部署开放；当前本机模式下请通过「添加服务商」配置个人模型或本机 Ollama。",
        whereToGet: "本机部署不提供官方邀请码通道，请改用个人模型服务商或本地模型。",
      },
    },
  },

  [HELP_TOPIC_IDS.BANGUMI]: {
    base: {
      title: "Bangumi 账户与数据源",
      purpose: "连接你的 Bangumi 番组计划账号，用于同步追番收藏、进度与评分，并在对话中查询相关条目信息。",
      required: "可选；不绑定仍可使用本地收藏与手动记录功能。",
      whereToGet: "登录 Bangumi 官方网站完成 OAuth 授权，或在 Bangumi 开发者/个人令牌页面生成访问令牌。",
      howToFill: "在数据源详情页由本人点击 OAuth 授权或粘贴访问令牌，完成后可手动执行连接测试或收藏同步。AI 不会读取或代填你的令牌。",
      successCriteria: "状态显示已连接，且连接测试成功并展示最近检查时间。",
      costAndQuota: "Bangumi 个人账户连接本身不收取额外费用；同步频次需遵守 Bangumi 平台接口限制。",
      failureGuidance: "若授权失败或提示连接超时，请确认网络可正常访问 Bangumi、授权未过期，必要时重新授权后再测。",
      howToRevoke: "可在「数据源 → Bangumi 个人账户」页面随时点击「断开连接」，同时也可在 Bangumi 官网撤销应用授权。",
    },
    overrides: {
      server_multi_user: {
        howToFill: "在个人 Bangumi 数据源页由本人完成 OAuth 授权或令牌绑定。你的凭据按当前账号独立加密保存，且绑定数据源不会自动授权 AI 调用对应工具。",
      },
    },
  },

  [HELP_TOPIC_IDS.TMDB]: {
    base: {
      title: "TMDB 个人凭据",
      purpose: "接入 TMDB 影视数据库以获取动画、剧集与电影的海报、简介、上映信息与外部条目元数据。",
      required: "可选；仅在使用 TMDB 元数据查询或补充海报信息时需要配置。",
      whereToGet: "登录 TMDB 官网，在「账号设置 → API」页面复制「API Read Access Token」（长令牌）。",
      howToFill: "在个人 TMDB 数据源表单中由本人粘贴 API Read Access Token 并保存，然后点击连接测试。Token 仅密文保存且绝不回显。",
      successCriteria: "显示「已保存」且连接测试通过，即可在元数据检索中正常使用 TMDB。",
      costAndQuota: "TMDB 非商业个人 API 通常免费，具体速率与使用条款以 TMDB 官方为准。",
      failureGuidance: "请确认粘贴的是「API Read Access Token」而非短版 API Key，并检查网络能否正常访问 TMDB 接口。",
      howToRevoke: "随时可在个人 TMDB 数据源页点击「移除凭据」，也可在 TMDB 官网重置或吊销令牌。",
    },
    overrides: {
      server_multi_user: {
        required: "云端模式下如需使用 TMDB，必须配置你本人的 TMDB API Read Access Token（云端不使用全局共享 Token）。",
      },
    },
  },

  [HELP_TOPIC_IDS.WEB_RETRIEVAL]: {
    base: {
      title: "网页检索",
      purpose: "允许助手在回答最新播映资讯、制作消息或站外资料时按规则发起实时网页搜索。",
      required: "可选；关闭或未配置时，助手仅基于对话与已有本地/数据源信息回答。",
      whereToGet: "在支持的网页检索服务商官网申请个人 API Key（若当前部署提供共享额度，可直接按页面提示使用）。",
      howToFill: "按需开启网页检索开关，设定单轮检索次数与每次结果条数上限，并选择是否每次调用前确认；个人 API Key 仅限在专用密钥弹窗由本人填写。",
      successCriteria: "网页检索处于已启用状态，且配置校验通过后，对话中可按设定策略发起网页检索并展示来源引用。",
      costAndQuota: "网页检索可能消耗共享额度或你个人检索服务商的付费调用额度；开启「每次调用前确认」或关闭付费调用可严格控制开销。",
      failureGuidance: "若提示无权限或未开放，说明当前部署未启用该能力；若检索失败，请检查个人密钥余额与网络连通性。",
      howToRevoke: "可随时关闭网页检索总开关、关闭允许付费调用，或在密钥弹窗中移除已保存的 API Key。",
    },
  },

  [HELP_TOPIC_IDS.MEMORY]: {
    base: {
      title: "记忆与个性化",
      purpose: "管理你的观影偏好、个人便签、自动记忆与后台学习选项，让助手在后续对话中更了解你的口味。",
      required: "可选；关闭后助手仍可正常对话，但不会跨会话记录或自动总结个人偏好。",
      whereToGet: "无需外部凭据；若开启后台自动学习，需你本人显式授权可用的模型通道。",
      howToFill: "按需开关隐私记忆、活动记录与学习选项，或手动添加/编辑个人偏好条目与便签。",
      successCriteria: "开关与偏好项保存成功并反映在当前设置摘要中。",
      costAndQuota: "手动记录与本地读取不产生额外费用；开启后台自动学习时，每次后台总结会消耗你已授权模型的少量额度。",
      failureGuidance: "若后台学习无法开启，请先确认已配置可用模型并完成本人后台模型授权。",
      howToRevoke: "可随时关闭自动记忆/学习开关、撤销后台模型授权，或逐条删除已保存的偏好与便签。",
    },
  },

  [HELP_TOPIC_IDS.STYLES]: {
    base: {
      title: "语气与风格",
      purpose: "选择或自定义助手回复时的表达风格、语气与详略程度。",
      required: "可选；未调整时使用默认平衡风格。",
      whereToGet: "应用内置多套预设风格，也可按个人喜好新建自定义风格。",
      howToFill: "点击预设卡片预览差异，或进入自定义风格表单填写名称、语气与长度偏好后确认应用。",
      successCriteria: "当前选中风格已标记生效，新发送的对话将按该风格偏好组织回复。",
      costAndQuota: "免费，不产生额外服务费用；较长回复风格可能会略微增加模型输出 Token 消耗。",
      failureGuidance: "若刷新后未生效，请确认已点击「确认应用」且浏览器未禁止本地存储。",
      howToRevoke: "随时可切回默认风格，或删除不需要的自定义风格。",
    },
  },

  [HELP_TOPIC_IDS.DATA_SOURCES]: {
    base: {
      title: "数据源管理",
      purpose: "集中查看并配置 Bangumi、TMDB 等外部作品与收藏数据源，统一管理绑定状态与连接检查。",
      required: "可选；所有数据源均为按需配置。",
      whereToGet: "在数据源列表中选择对应条目，进入详情页查看获取与授权步骤。",
      howToFill: "点击具体数据源卡片进入详情页，由本人完成授权、凭据填写与连接测试。",
      successCriteria: "对应数据源显示已连接或已保存且最近一次检查正常。",
      costAndQuota: "各数据源按对应第三方平台规则计费或免费提供，详见具体数据源说明。",
      failureGuidance: "若某项数据源显示未开放或不可用，说明当前部署或账号权限未开启该项，请以页面实时状态为准。",
      howToRevoke: "进入对应数据源详情页即可随时断开授权或清除凭据。",
    },
  },

  [HELP_TOPIC_IDS.INTEGRATIONS]: {
    base: {
      title: "插件与 MCP 扩展",
      purpose: "查看和管理可供助手调用的第一方及外部 MCP 工具扩展，控制工具开关与依赖数据源入口。",
      required: "可选；不影响基础聊天与收藏管理。",
      whereToGet: "第一方扩展内置于应用中；外部 MCP 服务由你自己准备兼容的服务地址与鉴权信息。",
      howToFill: "在扩展列表中选择服务进入详情页，开启或关闭允许的工具；若依赖数据源，请按直达链接前往数据源页配置。",
      successCriteria: "目标服务状态显示已启用，且所需依赖已就绪。",
      costAndQuota: "第一方扩展不收取额外订阅费，但助手调用工具会消耗对应模型的上下文与推理额度；外部 MCP 费用由对应服务方决定。",
      failureGuidance: "若提示缺少依赖数据源，请先前往对应数据源页完成配置并测试连通。",
      howToRevoke: "可随时在扩展详情页停用服务、关闭单个工具，或删除已添加的外部 MCP 服务。",
    },
  },

  [HELP_TOPIC_IDS.MCP]: {
    base: {
      title: "MCP 服务详情与权限",
      purpose: "管理单个 MCP 服务的启用状态、开放工具范围与连接配置，确保助手仅在你的授权范围内调用外部能力。",
      required: "可选；默认按安全最小权限配置。",
      whereToGet: "第一方服务无需额外获取；外部 MCP 需从可信服务提供方获取接口地址与访问凭据。",
      howToFill: "按需调整工具开关并确认保存；外部 MCP 的连接地址与凭据仅限本人填写提交，请勿接入不可信来源。",
      successCriteria: "保存后服务状态与允许工具列表已更新，且连接校验通过。",
      costAndQuota: "每次工具调用会将工具描述与返回结果计入对话模型 Token 消耗；外部服务如单独计费则由其自行结算。",
      failureGuidance: "若连接失败，请核对服务地址、网络连通性与鉴权信息；第一方数据源相关报错请先检查数据源绑定状态。",
      howToRevoke: "可随时关闭单个工具、停用该 MCP 服务，或删除外部 MCP 注册记录。",
    },
  },

  [HELP_TOPIC_IDS.ACCOUNT]: {
    base: {
      title: "账号与安全",
      purpose: "查看当前登录身份摘要与部署模式，并提供登录、恢复码重置入口与退出登录操作。",
      required: "无需在此填写额外配置；仅展示当前会话的只读身份信息。",
      whereToGet: "账号信息来自服务端当前会话；本地单用户模式无需密码或恢复码。",
      howToFill: "如需切换账号、重新登录或使用恢复码重置密码，请点击对应入口在统一认证弹窗中完成。",
      successCriteria: "页面准确反映当前登录状态、显示名称与部署模式。",
      costAndQuota: "完全免费；账号身份管理本身不消耗模型或检索额度。",
      failureGuidance: "若身份状态显示异常或未登录，请检查服务是否可达后重新登录。",
      howToRevoke: "可随时点击「退出登录」结束当前会话；云端模式下退出会同步清理当前标签页会话中的个人模型凭据。",
    },
  },

  [HELP_TOPIC_IDS.ACCOUNT_DELETE]: {
    base: {
      title: "清除个人数据与注销账号",
      purpose: "说明云端多用户模式下「清除个人数据」与「注销账号」的区别：清除个人数据会清空你在本服务的对话、偏好、收藏与个人绑定等数据，但保留当前账号与登录状态，可继续使用；注销账号会删除账号身份、登录凭据与全部会话并退出所有设备，操作完成后无法恢复。首版暂不提供自助数据导出功能。",
      required: "仅在云端多用户模式且使用账号本人密码登录时提供，属于按需执行的高风险操作；本地单用户模式不涉及账号注销。",
      whereToGet: "无需外部密钥或邀请码；确认前需由你本人输入当前账号密码进行身份复核。",
      howToFill: "在「设置 → 账号与安全」点击对应入口打开弹窗：先查看操作影响范围并输入当前密码完成身份复核，获取仅限本人当次使用且有效期为 5 分钟的单次确认凭证；随后手动输入指定确认文案（如「清除个人数据」或「注销账号」）并点击确认执行。AI 助手只能协助打开入口，绝不能代填密码、代领凭证或代为执行。",
      successCriteria: "清除个人数据完成后页面会展示清理结果并保持当前账号登录状态；注销账号完成后将撤销全部设备会话并返回未登录状态。如提示存在待清理项或结果暂不可确认，请勿盲目重复提交，先刷新核对当前账号状态。",
      costAndQuota: "完全免费，不消耗任何模型或检索额度。",
      failureGuidance: "若提示密码错误、尝试过于频繁或会话失效，请核对当前密码并重新登录后再试；若单次确认凭证已超过 5 分钟有效期或页面关闭导致凭证失效，请重新发起身份复核。已有系统备份不会即时改写，将按既定保留期限自然过期。",
      howToRevoke: "在最终点击确认执行前，随时关闭弹窗或取消即可中止，未使用的单次确认凭证会在 5 分钟后自动过期；一旦执行完成，已清除的数据或已注销的账号均无法自行撤销恢复，首版也不支持自助导出，请在操作前自行留存需要的内容。",
    },
    overrides: {
      local_single_user: {
        purpose: "清除个人数据与注销账号仅在云端多用户部署模式下提供；当前本机单用户模式不涉及云端账号注销。首版暂不提供自助数据导出功能。",
        whereToGet: "当前本机模式无需密码复核或云端确认凭证。",
      },
    },
  },

  [HELP_TOPIC_IDS.LEGAL]: {
    base: {
      title: "协议与隐私说明",
      purpose: "随时重新查阅当前云端服务生效的《用户协议》《隐私政策》、运营者信息、协议版本及对话自动清理状态。",
      required: "仅在云端多用户部署模式下提供，供已登录或访客用户只读查阅。",
      whereToGet: "协议版本与对话清理期限实时来自服务端公开配置接口，不在前端硬编码天数。",
      howToFill: "无需填写；点击「查看用户协议」或「查看隐私政策」即可在弹窗内阅读完整正文。",
      successCriteria: "页面展示当前版本号与服务端实际生效的对话清理策略。",
      costAndQuota: "完全免费，不涉及模型或外部服务调用。",
      failureGuidance: "若暂时无法读取协议元数据，请检查网络连接后点击「重试」。",
      howToRevoke: "本页为只读说明页；如协议更新，系统会在登录或注册流程中提示重新确认。",
    },
  },
};

export function isHelpTopicId(value: string): value is HelpTopicId {
  return Object.hasOwn(HELP_TOPIC_DEFINITIONS, value);
}

/**
 * 按 `(topicId, deploymentMode?)` 读取结构化的面向用户帮助条目。
 */
export function getHelpContent(
  topicId: HelpTopicId,
  deploymentMode?: HelpDeploymentMode,
): HelpContentEntry {
  const def = HELP_TOPIC_DEFINITIONS[topicId];
  const modeOverride = deploymentMode ? def.overrides?.[deploymentMode] : undefined;
  return {
    topicId,
    version: HELP_CONTENT_VERSION,
    deploymentMode: deploymentMode ?? "all",
    ...def.base,
    ...modeOverride,
  };
}

/**
 * 宽容字符串查表版本，供动态 `helpTopicId` / `setup_help` 入口使用。
 */
export function getHelpContentById(
  topicId: string | null | undefined,
  deploymentMode?: HelpDeploymentMode,
): HelpContentEntry | null {
  if (!topicId || !isHelpTopicId(topicId)) return null;
  return getHelpContent(topicId, deploymentMode);
}
