export type IdentityState = 'authenticated' | 'unauthenticated' | 'loading' | 'error';

export interface IdentityPresentation {
  badge: 'authenticated' | 'unauthenticated' | 'unknown';
  label: string;
  showLogin: boolean;
  showLogout: boolean;
}

export function getIdentityPresentation(state: IdentityState): IdentityPresentation {
  switch (state) {
    case 'authenticated':
      return { badge: 'authenticated', label: '已登录', showLogin: false, showLogout: true };
    case 'unauthenticated':
      return { badge: 'unauthenticated', label: '未登录', showLogin: true, showLogout: false };
    case 'loading':
      return { badge: 'unknown', label: '正在验证', showLogin: false, showLogout: false };
    case 'error':
      return { badge: 'unknown', label: '状态未知', showLogin: false, showLogout: false };
  }
}
