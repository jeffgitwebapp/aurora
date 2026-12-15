import { request } from "./adminApi";

const BASE = "/api/knowledge/versions";

export interface Blocker {
  document_id: string;
  source_id: string;
  title: string;
  reason: string;
}

export interface KbVersion {
  id: string;
  parent: string | null;
  active: boolean;
  demo: boolean;
  document_count: number;
  chunk_count: number;
  embedding_model: string;
  vector_collection: string;
  published_by: string | null;
  published_at: string;
}

export interface VersionsOverview {
  active: string | null;
  activated_at: string | null;
  versions: KbVersion[];
  draft: { document_count: number; ready: boolean; blockers: Blocker[] };
}

export function getVersions(token: string) {
  return request<VersionsOverview>(BASE, { token });
}

/** Publica o rascunho como versão nova e a ativa. Bloqueada → 409 `{message, blockers}`. */
export function publishVersion(token: string) {
  return request<KbVersion>(BASE, { token, method: "POST" });
}

export function activateVersion(token: string, id: string) {
  return request<KbVersion>(`${BASE}/${encodeURIComponent(id)}/activate`, {
    token,
    method: "POST",
  });
}

/** Lista de pendências que o backend devolve junto com o 409 da publicação. */
export function blockersOf(payload: unknown): Blocker[] {
  const detail = (payload as { detail?: { blockers?: unknown } } | null)
    ?.detail;
  return Array.isArray(detail?.blockers) ? (detail.blockers as Blocker[]) : [];
}
