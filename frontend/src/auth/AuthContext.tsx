import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api, type AuthUser } from '../api/client';

type AuthState = {
  user: AuthUser | null;
  loading: boolean;
  login: (username: string, password: string, accountType: 'user' | 'admin') => Promise<void>;
  register: (body: { username: string; password: string; display_name: string; email: string }) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const ctrl = new AbortController();
      const timer = window.setTimeout(() => ctrl.abort(), 8000);
      try {
        setUser((await api.auth.me({ signal: ctrl.signal })).user);
      } finally {
        window.clearTimeout(timer);
      }
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const value = useMemo<AuthState>(() => ({
    user,
    loading,
    login: async (username, password, accountType) => {
      const result = await api.auth.login({ username, password, account_type: accountType });
      setUser(result.user);
    },
    register: async (body) => {
      await api.auth.register(body);
    },
    logout: async () => {
      try { await api.auth.logout(); } finally { setUser(null); }
    },
    refresh,
  }), [user, loading, refresh]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth must be used inside AuthProvider');
  return value;
}
