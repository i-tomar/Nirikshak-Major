import { createContext } from 'react';
import type { AuthUser } from '../lib/api';

export interface AuthContextValue {
  user: AuthUser | null;
  isLoading: boolean;
  demoMode: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);
