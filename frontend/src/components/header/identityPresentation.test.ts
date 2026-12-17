import { describe, expect, it } from 'vitest';
import { getIdentityPresentation } from './identityPresentation';

describe('getIdentityPresentation', () => {
  it('shows logout only after GET /me authenticated successfully', () => {
    expect(getIdentityPresentation('authenticated')).toMatchObject({
      badge: 'authenticated',
      showLogout: true,
      showLogin: false,
    });
  });

  it('offers login only after the backend confirms there is no session', () => {
    expect(getIdentityPresentation('unauthenticated')).toMatchObject({
      badge: 'unauthenticated',
      showLogout: false,
      showLogin: true,
    });
  });

  it.each(['loading', 'error'] as const)(
    'does not claim authenticated status or offer auth actions during %s',
    (state) => {
      expect(getIdentityPresentation(state)).toMatchObject({
        badge: 'unknown',
        showLogout: false,
        showLogin: false,
      });
    },
  );
});
