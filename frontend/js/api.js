async function requestApi(path, { method = 'GET', body, chatAccount } = {}) {
  const res = await fetchApi(path, { method, body, chatAccount });
  if (res.status === 204) return;
  const data = await res.json().catch(() => null);
  if (data !== null) return data;
  throw new Error('后端返回了无法读取的响应。');
}

async function fetchApi(path, { method, body, chatAccount }) {
  const headers = new Headers();
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  if (chatAccount) headers.set('X-Chat-Account', chatAccount);
  const res = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body)
  }).catch(() => {
    throw new Error('无法连接后端，请检查服务是否已启动。');
  });
  if (res.ok) return res;
  const data = await res.json().catch(() => null);
  const detail = data?.detail;
  const message = typeof detail === 'string' ? detail : detail?.message;
  const error = new Error(message || `请求失败（HTTP ${res.status}）。`);
  error.status = res.status;
  error.traceId = detail?.trace_id;
  if (res.status === 422 && Array.isArray(detail)) error.validationErrors = detail;
  throw error;
}

async function streamChat(body, onEvent, chatAccount) {
  const res = await fetchApi('/api/chat/stream', { method: 'POST', body, chatAccount });
  if (!res.body || !res.headers.get('content-type')?.includes('application/x-ndjson')) {
    throw new Error('后端未返回聊天流。');
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  let traceId;
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += chunk.value;
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const event = JSON.parse(line);
        if (event.type === 'error') {
          const error = new Error(event.message);
          error.traceId = event.trace_id;
          throw error;
        }
        onEvent(event);
        if (event.type === 'done') traceId = event.trace_id;
      }
    }
    if (traceId === undefined || buffer.trim()) throw new Error('回复连接中断。');
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
