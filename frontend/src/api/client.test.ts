import { describe, expect, it, vi } from 'vitest';

import { api, ApiError, setUnauthorizedHandler, tokenStore, toApiError } from './client';

function fakeResponse(status: number, body?: unknown): Response {
  const text = body === undefined ? '' : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => text,
  } as Response;
}

describe('api client', () => {
  it('resolves DELETE requests that return 204 No Content to undefined', async () => {
    const fetchMock = vi.fn().mockResolvedValue(fakeResponse(204));
    vi.stubGlobal('fetch', fetchMock);

    await expect(api.delete('/services/abc')).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/services/abc');
    expect(init.method).toBe('DELETE');
  });

  it('sends the stored bearer token and a JSON body', async () => {
    tokenStore.set('token-123');
    const fetchMock = vi.fn().mockResolvedValue(fakeResponse(201, { id: 'svc-1' }));
    vi.stubGlobal('fetch', fetchMock);

    const created = await api.post<{ id: string }>('/services', { name: 'payments-api' });

    expect(created).toEqual({ id: 'svc-1' });
    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers.Authorization).toBe('Bearer token-123');
    expect(init.headers['Content-Type']).toBe('application/json');
    expect(init.body).toBe(JSON.stringify({ name: 'payments-api' }));
  });

  it('omits empty query values and serializes the rest', async () => {
    const fetchMock = vi.fn().mockResolvedValue(fakeResponse(200, { items: [], total: 0 }));
    vi.stubGlobal('fetch', fetchMock);

    await api.get('/alerts', {
      status: '',
      severity: 'high',
      open_only: true,
      limit: 100,
      q: undefined,
    });

    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/alerts?severity=high&open_only=true&limit=100');
  });

  it('maps structured error responses to ApiError with field errors', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      fakeResponse(422, {
        error: {
          code: 'validation_error',
          message: 'Request validation failed',
          details: [{ field: 'name', message: 'Name must be at least 2 characters' }],
        },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const failure = await api.post('/services', {}).catch((caught: unknown) => caught);

    expect(failure).toBeInstanceOf(ApiError);
    const apiError = failure as ApiError;
    expect(apiError.status).toBe(422);
    expect(apiError.code).toBe('validation_error');
    expect(apiError.message).toBe('Request validation failed');
    expect(apiError.fieldErrors).toEqual({ name: 'Name must be at least 2 characters' });
  });

  it('calls the unauthorized handler on a 401 for a signed-in session', async () => {
    tokenStore.set('expired-token');
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    const fetchMock = vi.fn().mockResolvedValue(
      fakeResponse(401, { error: { code: 'unauthorized', message: 'Invalid or expired token' } }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await expect(api.get('/auth/me')).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledTimes(1);
    setUnauthorizedHandler(null);
  });

  it('wraps non-ApiError failures as unknown errors', () => {
    const wrapped = toApiError(new Error('network down'));
    expect(wrapped).toBeInstanceOf(ApiError);
    expect(wrapped.code).toBe('unknown_error');
    expect(wrapped.message).toBe('network down');
    expect(toApiError(wrapped)).toBe(wrapped);
  });
});
