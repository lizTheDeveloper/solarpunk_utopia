import { authFetch } from './interceptors';
import { apiClient } from './client';

describe('every API call carries the session token', () => {
  beforeEach(() => {
    localStorage.setItem('solarpunk_auth_token', 'tok-123');
    sessionStorage.setItem('solarpunk_csrf_token', 'csrf-abc');
  });
  afterEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    vi.restoreAllMocks();
  });

  it('authFetch adds Authorization, and CSRF on writes', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response('{}'));
    vi.stubGlobal('fetch', fetchMock);
    await authFetch('/api/panic/status');
    await authFetch('/api/panic/duress-pin', { method: 'POST', body: '{}' });
    const [getInit, postInit] = fetchMock.mock.calls.map((c) => new Headers((c[1] as RequestInit).headers));
    expect(getInit.get('Authorization')).toBe('Bearer tok-123');
    expect(getInit.get('X-CSRF-Token')).toBeNull();
    expect(postInit.get('Authorization')).toBe('Bearer tok-123');
    expect(postInit.get('X-CSRF-Token')).toBe('csrf-abc');
  });

  it('apiClient (axios.create instance) also sends the token', async () => {
    let seen: Record<string, unknown> = {};
    apiClient.defaults.adapter = async (config) => {
      seen = { ...config.headers };
      return { data: {}, status: 200, statusText: 'OK', headers: {}, config };
    };
    await apiClient.get('/cells/my/cells');
    expect(seen['Authorization']).toBe('Bearer tok-123');
  });
});

describe('assertSafePath', () => {
  it('allows ordinary API paths', async () => {
    const { assertSafePath } = await import('./interceptors');
    expect(() => assertSafePath('/api/cells/abc-123?x=1')).not.toThrow();
    expect(() => assertSafePath('/api/vf/listings')).not.toThrow();
    expect(() => assertSafePath('http://localhost:8000/node/config/status')).not.toThrow();
    expect(() => assertSafePath('http://localhost:8000')).not.toThrow();
  });
  it.each(['/api/cells/../auth/set-password', '/api/cells/..', '/api/x/%2e%2e/y', '/api/x/a%2Fb', '/api/x/a\\b',
     '/api/x/.\t./auth', '/api/x/.\n./auth', '/api/x/./y', '/api/x/ ../y', '/api/x/%09', '//evil.example/api',
     'http://localhost:8000/api/x/../auth', 'http://localhost:8000/api/x/%2e%2e/auth', 'http://localhost:8000/api/./x'])(
    'refuses %s',
    async (bad) => {
      const { assertSafePath } = await import('./interceptors');
      expect(() => assertSafePath(bad)).toThrow();
    },
  );
});
