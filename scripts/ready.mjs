// Do not probe a private endpoint: the launcher has no account cookie.
export async function apiReady(request = fetch) {
  const response = await request('http://127.0.0.1:8787/openapi.json', {
    signal: AbortSignal.timeout(2000)
  });
  if (!response.ok) return false;
  const { paths } = await response.json();
  return Boolean(paths?.['/api/auth/me']?.get && paths?.['/api/projects']?.get);
}
