import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { api, AuthUser } from '../lib/api';
import { clearAccessToken, getAccessToken, setAccessToken } from '../lib/auth';
import { AuthContext, AuthContextValue } from './context';

const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === 'true';

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(
    DEMO_MODE
      ? { user_id: 'demo', username: 'Demo analyst', role: 'analyst', enabled: true }
      : null,
  );
  const [isLoading, setIsLoading] = useState(!DEMO_MODE && Boolean(getAccessToken()));

  useEffect(() => {
    let active = true;
    const expireSession = () => {
      clearAccessToken();
      setUser(null);
      setIsLoading(false);
    };
    window.addEventListener('nirikshak:unauthorized', expireSession);
    if (getAccessToken()) {
      api.getCurrentUser()
        .then((principal) => {
          if (active) setUser(principal);
        })
        .catch(() => {
          clearAccessToken();
          if (active) setUser(null);
        })
        .finally(() => {
          if (active) setIsLoading(false);
        });
    }
    return () => {
      active = false;
      window.removeEventListener('nirikshak:unauthorized', expireSession);
    };
  }, []);

  const value = useMemo<AuthContextValue>(() => ({
    user,
    isLoading,
    demoMode: DEMO_MODE,
    async login(username, password) {
      const response = await api.login(username, password);
      setAccessToken(response.access_token);
      try {
        setUser(await api.getCurrentUser());
      } catch (error) {
        clearAccessToken();
        throw error;
      }
    },
    logout() {
      clearAccessToken();
      setUser(DEMO_MODE
        ? { user_id: 'demo', username: 'Demo analyst', role: 'analyst', enabled: true }
        : null);
    },
  }), [isLoading, user]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
