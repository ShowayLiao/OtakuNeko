import { request } from './http';
import type { IdempotencyOptions } from './http';
import type {
  AuthBootstrap,
  LegalDocumentInfo,
  LocalSession,
  LocalSetupResult,
  PasswordChangeInput,
  PasswordLoginInput,
  PasswordLoginResult,
  PasswordRecoverInput,
  PasswordRecoverResult,
  PasswordRegisterInput,
  PasswordRegisterResult,
  User,
} from './types';

/** Browser authentication uses the HttpOnly session cookie only. */
export const authService = {
  setup(displayName: string, setupSecret: string, options: IdempotencyOptions = {}): Promise<LocalSetupResult> {
    return request<LocalSetupResult>('/auth/setup', {
      method: 'POST',
      body: { display_name: displayName },
      headers: { 'X-Local-Setup-Secret': setupSecret },
      ...options,
    });
  },

  loginLocal(options: IdempotencyOptions = {}): Promise<LocalSession> {
    return request<LocalSession>('/auth/sessions/local', { method: 'POST', ...options });
  },

  /** Anonymous, no-store deployment mode and supported sign-in methods. */
  bootstrap(): Promise<AuthBootstrap> {
    return request<AuthBootstrap>('/auth/bootstrap');
  },

  /** Anonymous, no-store public legal versions, operator metadata, and retention status. */
  legal(): Promise<LegalDocumentInfo> {
    return request<LegalDocumentInfo>('/auth/legal');
  },

  /** Cloud only: create a password account and receive a one-time recovery code. */
  register(
    input: PasswordRegisterInput,
    options: IdempotencyOptions = {},
  ): Promise<PasswordRegisterResult> {
    return request<PasswordRegisterResult>('/auth/register', {
      method: 'POST',
      body: input,
      ...options,
    });
  },

  /** Cloud only: password sign-in on the HttpOnly session cookie. */
  login(
    input: PasswordLoginInput,
    options: IdempotencyOptions = {},
  ): Promise<PasswordLoginResult> {
    return request<PasswordLoginResult>('/auth/login', {
      method: 'POST',
      body: input,
      ...options,
    });
  },

  /** Cloud only: rotate the recovery code and reset the password. */
  recover(
    input: PasswordRecoverInput,
    options: IdempotencyOptions = {},
  ): Promise<PasswordRecoverResult> {
    return request<PasswordRecoverResult>('/auth/password/recover', {
      method: 'POST',
      body: input,
      ...options,
    });
  },

  /** Cloud only: change the signed-in user's password. */
  changePassword(input: PasswordChangeInput, options: IdempotencyOptions = {}): Promise<void> {
    return request<void>('/auth/password/change', {
      method: 'POST',
      body: input,
      ...options,
    });
  },

  me(): Promise<User> {
    return request<User>('/me');
  },

  logout(options: IdempotencyOptions = {}): Promise<void> {
    return request<void>('/auth/session', { method: 'DELETE', ...options });
  },

  /** Cloud only: revoke every session of the signed-in user. */
  logoutAll(options: IdempotencyOptions = {}): Promise<void> {
    return request<void>('/auth/sessions', { method: 'DELETE', ...options });
  },
};
