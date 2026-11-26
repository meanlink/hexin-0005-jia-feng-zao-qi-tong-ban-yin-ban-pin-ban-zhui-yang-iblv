import {identity} from './session.js';

export async function api(path, options = {}) {
  const {body, ...init} = options;
  const token = identity()?.token;
  const headers = new Headers(init.headers);
  if (token) headers.set('Authorization', 'Bearer ' + token);
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  const result = await fetch('/api' + path, {
    ...init, headers, body: body === undefined ? undefined : JSON.stringify(body)
  });
  const data = await result.json().catch(() => ({}));
  if (!result.ok) {
    const detail = data.detail;
    let message;
    if (Array.isArray(detail)) {
      message = detail.map(item => item.loc?.join('.') + ' ' + item.msg).join('，');
    } else if (detail && typeof detail === 'object') {
      message = detail.message || detail.error || '操作失败';
    } else {
      message = detail || '操作失败';
    }
    const error = new Error(message);
    error.status = result.status;
    error.data = detail && typeof detail === 'object' ? detail : data;
    throw error;
  }
  return data;
}

export async function pollJob(id) {
  for (let attempt = 0; attempt < 80; attempt += 1) {
    const job = await api('/jobs/' + encodeURIComponent(id));
    if (job.status === 'done') return job.result;
    if (job.status === 'failed') throw new Error(job.error || '模型计算失败');
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error('计算仍在运行，请稍后查看');
}
