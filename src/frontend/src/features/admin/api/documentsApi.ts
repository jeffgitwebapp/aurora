/** Documentos da base (G3): lista, envio, detalhe, edição, remoção, reprocesso e download. */

import { request, requestFile } from "./adminApi";

export type DocumentState = "processing" | "draft" | "failed" | "removed";
export type ReviewStatus = "pending" | "approved" | "changes_requested";

export interface KnowledgeDocument {
  id: string;
  source_id: string;
  title: string;
  document_type: string;
  publisher: string;
  year: number;
  url: string;
  document_version: string;
  internal: boolean;
  format: string;
  file_name: string;
  file_size: number;
  state: DocumentState;
  failure_reason: string | null;
  review_status: ReviewStatus;
  review_note: string | null;
  reviewed_at: string | null;
  revision: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface DraftChunk {
  id: string;
  section: string;
  locator: string;
  citable_kind: string;
  citable_text: string;
  plain_summary: string | null;
  internal: boolean;
}

export interface DocumentDetail {
  document: KnowledgeDocument;
  chunks: DraftChunk[];
}

export interface DocumentFields {
  title: string;
  document_type: string;
  publisher: string;
  year: string;
  url: string;
  document_version: string;
  internal: boolean;
}

const BASE = "/api/knowledge/documents";

export function listDocuments(token: string, includeRemoved: boolean) {
  return request<KnowledgeDocument[]>(BASE, {
    token,
    query: { include_removed: includeRemoved || undefined },
  });
}

export function getDocument(token: string, id: string) {
  return request<DocumentDetail>(`${BASE}/${encodeURIComponent(id)}`, {
    token,
  });
}

function toForm(fields: Partial<DocumentFields>, file: File | null): FormData {
  const form = new FormData();
  for (const [key, value] of Object.entries(fields)) {
    if (value !== undefined) {
      form.set(key, typeof value === "boolean" ? String(value) : value.trim());
    }
  }
  if (file) {
    form.set("file", file, file.name);
  }
  return form;
}

export function uploadDocument(
  token: string,
  sourceId: string,
  fields: DocumentFields,
  file: File,
) {
  const form = toForm(fields, file);
  form.set("source_id", sourceId.trim());
  return request<KnowledgeDocument>(BASE, { token, form });
}

/** Só os campos alterados (e o arquivo, se houver) vão no PATCH. */
export function updateDocument(
  token: string,
  id: string,
  changes: Partial<DocumentFields>,
  file: File | null,
) {
  return request<KnowledgeDocument>(`${BASE}/${encodeURIComponent(id)}`, {
    token,
    method: "PATCH",
    form: toForm(changes, file),
  });
}

export function removeDocument(token: string, id: string) {
  return request<KnowledgeDocument>(`${BASE}/${encodeURIComponent(id)}`, {
    token,
    method: "DELETE",
  });
}

export function reprocessDocument(token: string, id: string) {
  return request<KnowledgeDocument>(
    `${BASE}/${encodeURIComponent(id)}/reprocess`,
    {
      token,
      method: "POST",
    },
  );
}

/** Baixa o original com o token no cabeçalho e entrega ao navegador como arquivo. */
export async function downloadOriginal(
  token: string,
  document: KnowledgeDocument,
) {
  const { blob, fileName } = await requestFile(
    `${BASE}/${encodeURIComponent(document.id)}/file`,
    { token },
  );
  const url = URL.createObjectURL(blob);
  const link = window.document.createElement("a");
  link.href = url;
  link.download = fileName ?? document.file_name;
  window.document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type ReviewDecision = "approved" | "changes_requested";

/** A revisão vale para a versão do texto aberta na tela; se mudou, o backend devolve 409. */
export function reviewDocument(
  token: string,
  id: string,
  decision: ReviewDecision,
  revision: number,
  note: string,
) {
  return request<KnowledgeDocument>(
    `${BASE}/${encodeURIComponent(id)}/review`,
    {
      token,
      json: { decision, revision, note: note.trim() || null },
    },
  );
}
