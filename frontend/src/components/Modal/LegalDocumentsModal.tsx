'use client';

import { Button, ConfigProvider, Modal, theme } from 'antd';
import { X } from 'lucide-react';
import type { LegalDocumentInfo } from '@/services/v2/types';

export type LegalDocumentTab = 'terms' | 'privacy';

interface LegalDocumentsModalProps {
  open: boolean;
  activeTab: LegalDocumentTab;
  onTabChange: (tab: LegalDocumentTab) => void;
  onClose: () => void;
  legalInfo: LegalDocumentInfo | null;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
}

function retentionSummary(
  legalInfo: LegalDocumentInfo | null,
  loading: boolean,
  error: string | null,
): string {
  if (loading && !legalInfo) return '正在读取服务端生效配置…';
  if (error || !legalInfo) return '暂时无法获取当前对话清理期限配置，请稍后重试。';
  const retention = legalInfo.conversation_retention;
  if (retention.status === 'enabled' && retention.days > 0) {
    return `已启用自动清理：对话在最后活跃 ${retention.days} 天后清理（不影响收藏、进度与周计划）。`;
  }
  return '未启用（当前不自动清理历史对话）。';
}

export default function LegalDocumentsModal({
  open,
  activeTab,
  onTabChange,
  onClose,
  legalInfo,
  loading = false,
  error = null,
  onRetry,
}: LegalDocumentsModalProps) {
  const { token } = theme.useToken();
  const operatorName = legalInfo?.operator_name?.trim() || 'NekoMeow 项目维护者（个人非营利）';
  const contactEmail = legalInfo?.contact_email?.trim() || '待公网发布前补充';
  const termsVersion = legalInfo?.terms_version ?? '暂未获取';
  const privacyVersion = legalInfo?.privacy_version ?? '暂未获取';
  const retentionText = retentionSummary(legalInfo, loading, error);

  const sectionTitleStyle = {
    margin: '14px 0 4px',
    fontSize: 14,
    fontWeight: 600,
    color: token.colorText,
  } as const;

  const paragraphStyle = {
    margin: '0 0 6px',
    fontSize: 13,
    lineHeight: 1.65,
    color: token.colorTextSecondary,
  } as const;

  const tabButtonStyle = (selected: boolean) => ({
    flex: 1,
    padding: '8px 12px',
    borderRadius: 10,
    border: `1px solid ${selected ? token.colorPrimary : token.colorSplit}`,
    background: selected ? token.colorPrimaryBg : 'transparent',
    color: selected ? token.colorPrimary : token.colorTextSecondary,
    fontSize: 14,
    fontWeight: selected ? 600 : 500,
    cursor: 'pointer',
  });

  return (
    <ConfigProvider theme={{ token: { colorBgElevated: token.colorBgContainer } }}>
      <Modal
        centered
        closable={false}
        footer={
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <Button type="primary" onClick={onClose}>
              返回表单
            </Button>
          </div>
        }
        open={open}
        title={activeTab === 'terms' ? 'NekoMeow 用户协议' : 'NekoMeow 隐私政策'}
        width={600}
        styles={{
          body: { maxHeight: '62dvh', overflowY: 'auto', padding: '8px 0 4px' },
          container: {
            border: `1px solid ${token.colorSplit}`,
            borderRadius: 16,
            maxWidth: 'calc(100vw - 32px)',
          },
        }}
        onCancel={onClose}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            marginBottom: 12,
          }}
        >
          <div role="tablist" aria-label="协议文档" style={{ display: 'flex', gap: 8, flex: 1 }}>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'terms'}
              style={tabButtonStyle(activeTab === 'terms')}
              onClick={() => onTabChange('terms')}
            >
              用户协议
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'privacy'}
              style={tabButtonStyle(activeTab === 'privacy')}
              onClick={() => onTabChange('privacy')}
            >
              隐私政策
            </button>
          </div>
          <Button
            type="text"
            aria-label="关闭协议弹窗"
            icon={<X size={18} />}
            onClick={onClose}
          />
        </div>

        <div
          style={{
            padding: '10px 12px',
            borderRadius: 10,
            background: token.colorFillQuaternary,
            fontSize: 12,
            lineHeight: 1.6,
            color: token.colorTextSecondary,
          }}
        >
          <div>
            <strong>项目定位：</strong>NekoMeow 为个人非营利项目。
          </div>
          <div>
            <strong>运营者：</strong>{operatorName} · <strong>联系邮箱：</strong>{contactEmail}
          </div>
          <div>
            <strong>当前版本：</strong>《用户协议》<code>{termsVersion}</code> · 《隐私政策》
            <code>{privacyVersion}</code>
          </div>
          <div>
            <strong>对话清理期限：</strong>{retentionText}
          </div>
          {error && onRetry ? (
            <div style={{ marginTop: 6 }}>
              <Button size="small" onClick={onRetry}>
                重试读取配置
              </Button>
            </div>
          ) : null}
        </div>

        {activeTab === 'terms' ? (
          <div role="tabpanel" aria-label="用户协议正文" style={{ marginTop: 8 }}>
            <h3 style={sectionTitleStyle}>1. 服务定位与账号规范</h3>
            <p style={paragraphStyle}>
              NekoMeow 是面向个人作品记录、日程规划与 AI 对话辅助的个人非营利项目（云端体验版）。请妥善保管用户名、密码与仅显示一次的恢复码，不得冒充他人、恶意攻击服务、批量滥用资源或利用本服务发布违法违规内容。
            </p>
            <h3 style={sectionTitleStyle}>2. AI 输出局限</h3>
            <p style={paragraphStyle}>
              对话回复由第三方或你自行配置的 AI 模型生成，可能出现事实错误、遗漏或过时信息，仅供参考，不构成专业建议。请在使用推荐、排期或外部资料前自行核实关键信息。
            </p>
            <h3 style={sectionTitleStyle}>3. 数据来源与第三方服务</h3>
            <p style={paragraphStyle}>
              作品资料、同步与检索能力可能接入 Bangumi、TMDB、你配置的模型服务商及联网检索服务商。相关内容版权、可用性与服务条款归各自平台所有。
            </p>
            <h3 style={sectionTitleStyle}>4. 第三方费用</h3>
            <p style={paragraphStyle}>
              若你使用个人模型 API Key（BYOK）或个人联网检索 Key，相关调用费用由你直接向对应服务商承担。若使用受邀体验额度，仅在额度与规则范围内可用。
            </p>
            <h3 style={sectionTitleStyle}>5. 同意与版本更新</h3>
            <p style={paragraphStyle}>
              协议更新后，服务端会发布新版本标识，并在登录或注册时提示你重新阅读与确认。本协议仅适用于云端多用户模式；本地单用户版遵循仓库开源许可协议。
            </p>
          </div>
        ) : (
          <div role="tabpanel" aria-label="隐私政策正文" style={{ marginTop: 8 }}>
            <h3 style={sectionTitleStyle}>1. 我们处理的数据</h3>
            <p style={paragraphStyle}>
              为提供云端账号与同步体验，我们处理你的账号基础信息（用户名、显示名、密码与恢复码哈希、协议同意版本与时间）、对话及你主动上传的附件、收藏记录、观看/阅读进度、周计划日程以及个人偏好设置。
            </p>
            <h3 style={sectionTitleStyle}>2. BYOK 与第三方凭据处理</h3>
            <p style={paragraphStyle}>
              <strong>个人模型 API Key（BYOK）：</strong>在云端模式下按账号隔离仅保存在当前浏览器会话（sessionStorage），主动退出或切换账号时自动清除。
            </p>
            <p style={paragraphStyle}>
              <strong>数据源与检索凭据：</strong>个人 Bangumi 授权凭据、个人 TMDB Token 与个人联网检索 Key 仅用于你本人发起的对应请求，在服务端按账号隔离加密保存，不会回显明文。
            </p>
            <h3 style={sectionTitleStyle}>3. 对话清理、收藏与日程</h3>
            <p style={paragraphStyle}>
              当前服务端对话自动清理配置：{retentionText} 收藏记录、进度与周计划独立存储，不随对话自动清理一并删除。
            </p>
            <h3 style={sectionTitleStyle}>4. Cookie 与安全</h3>
            <p style={paragraphStyle}>
              我们仅使用维持登录状态所必需的 <code>HttpOnly</code>、<code>SameSite</code> 会话 Cookie（HTTPS 下启用 <code>Secure</code>），不使用广告追踪 Cookie。
            </p>
            <h3 style={sectionTitleStyle}>5. 权利申请、注销与联系渠道</h3>
            <p style={paragraphStyle}>
              本轮暂不提供自助数据导出功能。你可在账号设置中管理后续开放的数据清除与注销流程，或通过上述联系邮箱联系运营者处理相关请求。公网正式发布前，运营者将核实并补充真实署名、联系邮箱与实际接入清单。
            </p>
            <p style={paragraphStyle}>
              其他独立用途如需单独同意，我们将在对应功能中另行提示，不以本次登录/注册勾选代替。
            </p>
          </div>
        )}
      </Modal>
    </ConfigProvider>
  );
}
