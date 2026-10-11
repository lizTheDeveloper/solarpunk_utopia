/**
 * Auth Context - Simple session-based authentication
 *
 * Manages user login state and provides auth functions to the app.
 */

import React, { createContext, useContext, useState, useEffect } from 'react';
import axios from 'axios';
import { securityManager } from '../services/securityManager';

interface User {
  id: string;
  name: string;
  email?: string | null;
  created_at: string;
  last_login?: string | null;
  settings: Record<string, any>;
}

interface AuthContextType {
  user: User | null;
  token: string | null;
  loading: boolean;
  login: (name: string, password: string) => Promise<void>;
  register: (name: string, password: string) => Promise<void>;
  logout: () => void;
  isAuthenticated: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

const AUTH_TOKEN_KEY = 'solarpunk_auth_token';
const AUTH_USER_KEY = 'solarpunk_auth_user';

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const isAuthenticated = !!user && !!token;

  // Load auth from localStorage on mount
  useEffect(() => {
    const loadAuth = async () => {
      const storedToken = localStorage.getItem(AUTH_TOKEN_KEY);
      const storedUser = localStorage.getItem(AUTH_USER_KEY);

      if (storedToken && storedUser) {
        try {
          // Verify token is still valid
          const response = await axios.get('/auth/me', {
            headers: { Authorization: `Bearer ${storedToken}` }
          });

          setToken(storedToken);
          setUser(response.data);
        } catch (error) {
          const status = (error as { response?: { status?: number } })?.response?.status;
          if (status === 401) {
            // Only a 401 means the session is actually expired
            console.log('Stored session expired, clearing auth');
            localStorage.removeItem(AUTH_TOKEN_KEY);
            localStorage.removeItem(AUTH_USER_KEY);
          } else {
            // Network error or backend trouble: the session may still be
            // valid, so keep it rather than logging the person out
            console.log('Could not verify stored session, keeping it');
            setToken(storedToken);
            try {
              setUser(JSON.parse(storedUser) as User);
            } catch {
              setUser(null);
            }
          }
        }
      }

      setLoading(false);
    };

    loadAuth();
  }, []);

  // GAP-108: track inactivity and auto-lock while authenticated.
  // The app only locks once the user has a PIN on file (otherwise the
  // user would be locked out with no way to unlock).
  useEffect(() => {
    if (loading) return;
    if (!isAuthenticated) {
      securityManager.stop();
      return;
    }

    let cancelled = false;
    securityManager
      .fetchPinStatus()
      .then((pinSet) => {
        if (!cancelled) securityManager.setPinConfigured(pinSet);
      })
      .catch(() => {
        if (!cancelled) securityManager.setPinConfigured(false);
      });
    securityManager.start();

    return () => {
      cancelled = true;
      securityManager.stop();
    };
  }, [isAuthenticated, loading]);

  const startSession = (data: { user: User; token: string }) => {
    setUser(data.user);
    setToken(data.token);
    localStorage.setItem(AUTH_TOKEN_KEY, data.token);
    localStorage.setItem(AUTH_USER_KEY, JSON.stringify(data.user));
  };

  // Sign in to an existing account (name + password)
  const login = async (name: string, password: string) => {
    const response = await axios.post('/auth/login', { name, password });
    startSession(response.data);
  };

  // Create a new account; an existing name is refused (409)
  const register = async (name: string, password: string) => {
    const response = await axios.post('/auth/register', { name, password });
    startSession(response.data);
  };

  const logout = () => {
    setUser(null);
    setToken(null);
    localStorage.removeItem(AUTH_TOKEN_KEY);
    localStorage.removeItem(AUTH_USER_KEY);
  };

  const value: AuthContextType = {
    user,
    token,
    loading,
    login,
    register,
    logout,
    isAuthenticated,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
