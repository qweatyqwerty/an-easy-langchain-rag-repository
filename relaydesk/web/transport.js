const terminal = new Set(["succeeded", "failed", "canceled"]);

export const customerFor = id => sessionStorage.getItem("customer:" + id) || "";

export function workspace(id, suffix) {
  const customer = customerFor(id);
  if (customer && /^\/(threads|memories|summary)(?:[/?]|$)/.test(suffix)) {
    suffix += (suffix.includes("?") ? "&" : "?") + "customer=" + encodeURIComponent(customer);
  }
  return `/api/workspaces/${encodeURIComponent(id)}${suffix}`;
}

export async function request(path, { method = "GET", body, key, signal } = {}) {
  const headers = {};
  if (key) headers["Idempotency-Key"] = key;
  if (body !== undefined && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const response = await fetch(path, { method, headers, body, signal });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? "请检查输入格式或长度。" : data.detail;
    throw Object.assign(new Error(detail || "操作未完成，请重试。"), {
      status: response.status,
      conflictingId: data.conflicting_id
    });
  }
  return data;
}

export function watchJob(id, jobId, handlers) {
  const base = workspace(id, `/jobs/${jobId}`);
  const controller = new AbortController();
  let source = null;
  let timer = null;
  let reconnects = 0;
  let seen = 0;

  function stop() {
    controller.abort();
    source?.close();
    clearTimeout(timer);
  }

  function finish(job) {
    if (controller.signal.aborted) return;
    stop();
    handlers.done(job);
  }

  async function poll() {
    if (controller.signal.aborted) return;
    try {
      const status = await request(base, { signal: controller.signal });
      if (terminal.has(status.status)) finish(status);
      else timer = setTimeout(poll, 750);
    } catch (error) {
      if (controller.signal.aborted) return;
      stop();
      handlers.error?.(error);
    }
  }

  if (typeof EventSource === "undefined") {
    poll();
    return stop;
  }

  source = new EventSource(`${base}/events`);
  source.addEventListener("stage", event => {
    const entry = JSON.parse(event.data);
    if (entry.seq <= seen) return;
    seen = entry.seq;
    reconnects = 0;
    handlers.stage?.(entry);
  });
  source.addEventListener("done", event => finish(JSON.parse(event.data)));
  source.onerror = () => {
    if (!controller.signal.aborted && ++reconnects >= 2) {
      source.close();
      poll();
    }
  };
  return stop;
}
