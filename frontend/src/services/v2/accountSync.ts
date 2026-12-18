import { request } from './http';
import type { IdempotencyOptions } from './http';
import type { BindingView, RemoteSnapshotPage } from './types';

export const accountSyncService = {
  listBindings(): Promise<BindingView[]> {
    return request<BindingView[]>('/account-bindings');
  },

  createBinding(
    provider: string,
    credential: string,
    options: IdempotencyOptions = {},
  ): Promise<BindingView> {
    return request<BindingView>('/account-bindings', {
      method: 'POST',
      body: { provider },
      headers: { 'x-provider-credential': credential },
      ...options,
    });
  },

  revokeBinding(bindingId: string, options: IdempotencyOptions = {}): Promise<BindingView> {
    return request<BindingView>(
      `/account-bindings/${encodeURIComponent(bindingId)}/revoke`,
      { method: 'POST', ...options },
    );
  },

  /**
   * 基于已绑定的账户凭据创建远端收藏快照；凭据由后端从绑定中读取，
   * 不再由页面传入。
   */
  createSnapshot(
    bindingId: string,
    options: IdempotencyOptions = {},
  ): Promise<RemoteSnapshotPage> {
    return request<RemoteSnapshotPage>(
      `/account-bindings/${encodeURIComponent(bindingId)}/snapshots`,
      { method: 'POST', ...options },
    );
  },

};
