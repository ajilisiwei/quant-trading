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

  let envelope: Envelope<T>;
  try {
    envelope = await response.json();
  } catch {
    throw new ApiError({
      code: "INVALID_RESPONSE",
      message: `服务器返回非 JSON（${response.status}）`,
      requestId: "n/a",
      status: response.status,
    });
  }

  // 401 等 FastAPI HTTPException 的响应里 envelope 在 detail 字段里
  const inner =
    "detail" in (envelope as object) && (envelope as { detail?: Envelope<T> }).detail
      ? (envelope as unknown as { detail: Envelope<T> }).detail
      : envelope;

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
