/** Rótulos em português dos valores devolvidos pelo backend (só apresentação). */

import type { DocumentState, ReviewStatus } from "../api/documentsApi";

export const DOCUMENT_TYPES: ReadonlyArray<[string, string]> = [
  ["legislacao", "Legislação"],
  ["jurisprudencia", "Jurisprudência"],
  ["guia-oficial", "Guia oficial"],
  ["guia-sociedade-civil", "Guia da sociedade civil"],
  ["dados", "Dados e pesquisas"],
  ["literatura-cientifica", "Literatura científica"],
  ["referencia-tecnica-profissional", "Referência técnica profissional"],
  ["norma-tecnica-profissional", "Norma técnica profissional"],
];

const TYPE_LABELS = Object.fromEntries(DOCUMENT_TYPES);

export function typeLabel(value: string): string {
  return TYPE_LABELS[value] ?? value;
}

export const STATE_LABELS: Record<DocumentState, string> = {
  processing: "Processando",
  draft: "Pronto",
  failed: "Falhou",
  removed: "Removido",
};

export const REVIEW_LABELS: Record<ReviewStatus, string> = {
  pending: "Aguardando revisão",
  approved: "Aprovado",
  changes_requested: "Alterações pedidas",
};

const DATE_FORMAT = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short",
  timeStyle: "short",
});

export function formatDate(value: string | null): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : DATE_FORMAT.format(date);
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(0)} KB`;
  }
  return `${(bytes / 1024 / 1024).toFixed(1).replace(".", ",")} MB`;
}

export const ACCEPTED_FILES = ".pdf,.docx,.txt,.md";
export const MAX_FILE_BYTES = 20 * 1024 * 1024;
