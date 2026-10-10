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
