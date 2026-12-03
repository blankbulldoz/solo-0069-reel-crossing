export const api = '/reel/api';

export async function request(path, data) {
  const response = await fetch(`${api}${path}`, data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.message ?? '操作未完成');
  return body;
}
