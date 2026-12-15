/**
 * Cliente HTTP da área /admin. O token fica só em memória e vai no cabeçalho
 * Authorization; nunca na URL. Os textos de erro vêm do backend (GR-03).
 */

export class AdminApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly payload: unknown = null,
  ) {
    super(message);
  }
}

const FALLBACK_MESSAGES: Record<number, string> = {
  0: "Não foi possível conectar ao serviço. Verifique a conexão e tente novamente.",
  401: "Sua sessão terminou. Entre de novo.",
  403: "Seu acesso não permite esta ação.",
  413: "O arquivo passa do limite de 20 MB.",
  503: "Serviço indisponível no momento. Tente de novo em instantes.",
};

/** Texto do backend: `detail` (string) ou `detail.message`; senão um texto genérico. */
export function errorMessage(status: number, payload: unknown): string {
  const detail = (payload as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  const nested = (detail as { message?: unknown } | null)?.message;
  if (typeof nested === "string" && nested.trim()) {
    return nested;
  }
  return (
    FALLBACK_MESSAGES[status] ??
    `Não foi possível concluir (HTTP ${status}). Tente novamente.`
  );
}

export interface RequestOptions {
  token?: string | null;
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  json?: unknown;
  form?: FormData;
  query?: Record<string, string | number | boolean | undefined | null>;
}

async function send(path: string, options: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = {};
  if (options.token) {
    headers.Authorization = `Bearer ${options.token}`;
  }
  let body: BodyInit | undefined;
  if (options.form) {
    body = options.form;
  } else if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.json);
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  const url = params.size ? `${path}?${params}` : path;
  try {
    return await fetch(url, {
      method: options.method ?? (body ? "POST" : "GET"),
      headers,
      body,
      cache: "no-store",
      credentials: "omit",
    });
  } catch {
    throw new AdminApiError(FALLBACK_MESSAGES[0], 0);
  }
}

async function raiseFor(response: Response): Promise<void> {
  if (response.ok) {
    return;
  }
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    // Sem corpo JSON: o status decide o texto.
  }
  throw new AdminApiError(
    errorMessage(response.status, payload),
    response.status,
    payload,
  );
}

/** Chamada JSON; 204 devolve null. */
export async function request<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const response = await send(path, options);
  await raiseFor(response);
  if (response.status === 204) {
    return null as T;
  }
  try {
    return (await response.json()) as T;
  } catch {
    throw new AdminApiError(
      "A resposta do servidor está em um formato inesperado.",
      502,
    );
  }
}

/** Arquivo como anexo (download com o token no cabeçalho). */
export async function requestFile(
  path: string,
  options: RequestOptions = {},
): Promise<{ blob: Blob; fileName: string | null }> {
  const response = await send(path, options);
  await raiseFor(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  const plain = /filename="([^"]+)"/i.exec(disposition)?.[1];
  let fileName: string | null = plain ?? null;
  if (encoded) {
    try {
      fileName = decodeURIComponent(encoded);
    } catch {
      // Mantém o nome simples.
    }
  }
  return { blob: await response.blob(), fileName };
}
