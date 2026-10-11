/**
 * API Interceptors - Handle auth tokens and CSRF protection
 */

import axios, { AxiosInstance, InternalAxiosRequestConfig } from 'axios';
import { apiClient } from './client';

const AUTH_TOKEN_KEY = 'solarpunk_auth_token';
const CSRF_TOKEN_KEY = 'solarpunk_csrf_token';

// Methods that require CSRF protection
const CSRF_METHODS = ['POST', 'PUT', 'PATCH', 'DELETE'];

// Fetch CSRF token from server
async function fetchCsrfToken(): Promise<string> {
  const response = await axios.post('/auth/csrf-token', {}, {
    // Skip the interceptor for this request to avoid infinite loop
    headers: { 'X-Skip-CSRF': 'true' }
  });
  const token = response.data.csrf_token;
  sessionStorage.setItem(CSRF_TOKEN_KEY, token);
  return token;
}

// Get cached CSRF token or fetch new one
async function getCsrfToken(): Promise<string> {
  let token = sessionStorage.getItem(CSRF_TOKEN_KEY);
  if (!token) {
    token = await fetchCsrfToken();
  }
  return token;
}

/**
 * Ids from the URL bar end up in request paths. A dot segment or an encoded
 * slash/dot there would let a crafted link steer a signed-in request to a
 * different endpoint, so such requests are refused before any credentials
 * are attached.
 */
export function assertSafePath(url: string): void {
  const raw = url.split(/[?#]/)[0];
  // Let the URL parser itself decide what the path becomes, so there is no
  // gap between what we check and what is sent: it strips tabs/newlines,
  // resolves dot segments and rewrites backslashes. Any change means the
  // path was not what it looked like. Encoded dots/slashes are refused too,
  // because servers and proxies may decode them later.
  // Compare the path text exactly as written against what the parser makes
  // of the same string (never parser output against parser output).
  const absolute = /^[a-z][a-z0-9+.-]*:/i.test(raw);
  const writtenPath = absolute ? raw.replace(/^[a-z][a-z0-9+.-]*:\/\/[^/]*/i, '') || '/' : raw;
  const resolved = absolute ? new URL(raw).pathname : new URL(raw, 'http://local.invalid/').pathname;
  const plain = writtenPath;
  if (
    /[\u0000-\u0020\u007f\\]/.test(raw) ||
    /%(2e|2f|5c|00|09|0a|0d)/i.test(raw) ||
    resolved !== plain
  ) {
    throw new Error(`Refusing request with an unsafe path: ${JSON.stringify(raw)}`);
  }
}

// Add auth token and CSRF token to requests
async function attachAuth(config: InternalAxiosRequestConfig) {
  assertSafePath(config.url || '');
  const authToken = localStorage.getItem(AUTH_TOKEN_KEY);
  if (authToken) {
    config.headers.Authorization = `Bearer ${authToken}`;
  }

  // Add CSRF token for state-changing methods (skip if marked)
  const method = config.method?.toUpperCase() || 'GET';
  if (CSRF_METHODS.includes(method) && !config.headers['X-Skip-CSRF']) {
    try {
      const csrfToken = await getCsrfToken();
      config.headers['X-CSRF-Token'] = csrfToken;
    } catch (error) {
      console.warn('Failed to get CSRF token:', error);
    }
  }

  // Remove the skip marker so it doesn't get sent to server
  delete config.headers['X-Skip-CSRF'];
  return config;
}

/**
 * fetch() with the same auth + CSRF headers the axios clients send.
 * Every API call needs the session token: the backend refuses anonymous
 * callers on all non-public routes.
 */
export async function authFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  assertSafePath(typeof input === 'string' ? input : input instanceof URL ? input.pathname : input.url);
  const headers = new Headers(init.headers);
  const authToken = localStorage.getItem(AUTH_TOKEN_KEY);
  if (authToken && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${authToken}`);
  }
  const method = (init.method || 'GET').toUpperCase();
  if (CSRF_METHODS.includes(method) && !headers.has('X-CSRF-Token')) {
    try {
      headers.set('X-CSRF-Token', await getCsrfToken());
    } catch (error) {
      console.warn('Failed to get CSRF token:', error);
    }
  }
  return fetch(input, { credentials: 'include', ...init, headers });
}

// Handle 401 and 403 responses
async function handleAuthErrors(client: AxiosInstance, error: any) {
    const status = error.response?.status;

    if (status === 401) {
      // Clear invalid token
      localStorage.removeItem(AUTH_TOKEN_KEY);
      localStorage.removeItem('solarpunk_auth_user');

      // Redirect to login if not already there
      if (!window.location.pathname.includes('/login')) {
        window.location.href = '/login';
      }
    } else if (status === 403 && error.response?.data?.detail?.includes('CSRF')) {
      // CSRF token expired or invalid, clear and retry once
      sessionStorage.removeItem(CSRF_TOKEN_KEY);

      // Retry the original request with a fresh token
      const config = error.config;
      if (!config._csrfRetry) {
        config._csrfRetry = true;
        const newToken = await fetchCsrfToken();
        config.headers['X-CSRF-Token'] = newToken;
        return client(config);
      }
    }

    return Promise.reject(error);
  }

for (const client of [axios, apiClient] as AxiosInstance[]) {
  client.interceptors.request.use(attachAuth, (error) => Promise.reject(error));
  client.interceptors.response.use((response) => response, (error) => handleAuthErrors(client, error));
}

export default axios;
