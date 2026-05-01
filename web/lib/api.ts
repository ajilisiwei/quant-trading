/**
 * API 客户端：统一处理 Bearer Token + 信封解包 + 错误抛出。
 *
 * 用法：
 *   const account = await api<Account>('/api/account');
 *   await api('/api/account/manual_order', { method: 'POST', body: ... });
 */

export interface Envelope<T> {
  ok: boolean;
  data?: T;
  error?: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
  meta: {
    request_id: string;
    ts: string;
    duration_ms?: number | null;
  };
}

export class ApiError extends Error {
  code: string;
  details?: Record<string, unknown>;
  requestId: string;
  status: number;

  constructor(opts: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
    requestId: string;
    status: number;
  }) {
    super(opts.message);
    this.code = opts.code;
    this.details = opts.details;
    this.requestId = opts.requestId;
    this.status = opts.status;
    this.name = "ApiError";
  }
}

const TOKEN_KEY = "qt:api_token";

/**
 * 读取 token。
 * 浏览器：从 localStorage（开发期方便）。
 * 服务器侧（SSR）：从环境变量。
 */
export function getApiToken(): string | null {
  if (typeof window !== "undefined") {
    return localStorage.getItem(TOKEN_KEY);
  }
  return process.env.QT_API_TOKEN ?? null;
}

export function setApiToken(token: string): void {
  if (typeof window !== "undefined") {
    localStorage.setItem(TOKEN_KEY, token);
  }
}

export function clearApiToken(): void {
  if (typeof window !== "undefined") {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export interface ApiOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  // 是否需要 Bearer token（默认 true，仅 /api/health 是 false）
  requireAuth?: boolean;
}

export async function api<T = unknown>(
  path: string,
  options: ApiOptions = {},
): Promise<T> {
  const { body, requireAuth = true, headers, ...rest } = options;

  const finalHeaders = new Headers(headers);
  if (!finalHeaders.has("Content-Type") && body !== undefined) {
    finalHeaders.set("Content-Type", "application/json");
  }

  if (requireAuth) {
    const token = getApiToken();
    if (token) {
      finalHeaders.set("Authorization", `Bearer ${token}`);
    }
  }

  const response = await fetch(path, {
    ...rest,
    headers: finalHeaders,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });

  let envelope: Envelope<T> | { detail?: Envelope<T> } | Record<string, unknown>;
  try {
    envelope = await response.json();
  } catch {
    throw new ApiError({
      code: "INVALID_RESPONSE",
      message: `服务器返回非 JSON（${response.status}）。检查后端是否启动以及 web/.env.local 的 NEXT_PUBLIC_API_BASE 是否指向正确的端口。`,
      requestId: "n/a",
      status: response.status,
    });
  }

  // 401 等 FastAPI HTTPException 的响应里 envelope 在 detail 字段里
  const wrapper = envelope as { detail?: Envelope<T>; ok?: unknown };
  const inner: Envelope<T> | undefined =
    wrapper.detail && typeof wrapper.detail === "object"
      ? wrapper.detail
      : (envelope as Envelope<T>);

  // 校验响应符合我们的信封格式（防止前端转发到了错误的后端服务）
  if (!inner || typeof inner.ok !== "boolean") {
    const preview =
      typeof envelope === "object"
        ? JSON.stringify(envelope).slice(0, 120)
        : String(envelope).slice(0, 120);
    throw new ApiError({
      code: "WRONG_BACKEND",
      message:
        `响应格式不是 quant-trading 信封（HTTP ${response.status}）。可能 NEXT_PUBLIC_API_BASE 指向了别的服务。响应预览: ${preview}`,
      requestId: "n/a",
      status: response.status,
    });
  }

  if (!inner.ok) {
    const err = inner.error ?? {
      code: "UNKNOWN",
      message: "未知错误",
    };
    throw new ApiError({
      code: err.code,
      message: err.message,
      details: err.details,
      requestId: inner.meta?.request_id ?? "n/a",
      status: response.status,
    });
  }

  return inner.data as T;
}

// ─────────────────────────────────────────────────────────── //
// SSE：浏览器原生 EventSource 不支持自定义 header，token 走 ?token= 查询参数
// （后端 require_token 已支持该方式）
// ─────────────────────────────────────────────────────────── //

export interface ServerEvent {
  type: string;
  data: Record<string, unknown>;
  ts: string;
}

interface SubscribeOptions {
  /** 收到事件时调用 */
  onEvent: (ev: ServerEvent) => void;
  /** 流结束（done / error）时调用 */
  onClose?: () => void;
}

/**
 * 订阅一个 SSE 端点；token 自动注入到 ``?token=``.
 *
 * 返回一个清理函数，调用后断开订阅。
 */
export function subscribeSSE(
  path: string,
  { onEvent, onClose }: SubscribeOptions,
): () => void {
  const token = getApiToken();
  const sep = path.includes("?") ? "&" : "?";
  const url = token
    ? `${path}${sep}token=${encodeURIComponent(token)}`
    : path;
  const es = new EventSource(url);
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    es.close();
    onClose?.();
  };
  es.onmessage = (e) => {
    try {
      const parsed: ServerEvent = JSON.parse(e.data);
      onEvent(parsed);
      if (parsed.type === "done" || parsed.type === "error") {
        close();
      }
    } catch {
      // 单条解析错误不破坏流
    }
  };
  es.onerror = () => {
    close();
  };
  return close;
}
