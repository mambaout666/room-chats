export async function request(path, options) {
  const response = await fetch('/api' + path, options);
  if (response.status === 204) return;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(data?.detail || '服务暂不可用，请稍后重试。');
    error.status = response.status;
    throw error;
  }
  return data;
}

export function post(path, body) {
  return request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
}
