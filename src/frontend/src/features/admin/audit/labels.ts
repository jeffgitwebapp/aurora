import type { AuditAction, AuditEvent } from "../api/auditApi";

export const ACTION_LABELS: Record<AuditAction, string> = {
  login: "Entrada",
  logout: "Saída",
  password_changed: "Troca de senha",
  access_denied: "Acesso negado",
  user_created: "Pessoa criada",
  user_updated: "Acesso alterado",
  password_reset: "Senha provisória gerada",
  profile_created: "Perfil criado",
  profile_updated: "Perfil alterado",
  document_uploaded: "Documento enviado",
  document_updated: "Documento alterado",
  document_removed: "Documento removido",
  document_reprocessed: "Documento processado de novo",
  document_downloaded: "Original baixado",
  document_reviewed: "Documento revisado",
  version_published: "Versão publicada",
  version_activated: "Versão ativada",
  version_deleted: "Versão apagada",
};

export const OUTCOME_LABELS: Record<AuditEvent["outcome"], string> = {
  success: "Feito",
  failed: "Falhou",
  denied: "Negado",
};

export const TARGET_LABELS: Record<string, string> = {
  user: "Pessoa",
  profile: "Perfil",
  document: "Documento",
  kb_version: "Versão da base",
};

/** Detalhes são metadados curtos (nunca senha nem texto); mostrados como vêm. */
export function formatDetail(value: AuditEvent["details"][string]): string {
  if (Array.isArray(value)) {
    return value.length > 0 ? value.join(", ") : "nenhum";
  }
  if (value === null) {
    return "—";
  }
  if (typeof value === "boolean") {
    return value ? "sim" : "não";
  }
  return String(value);
}
