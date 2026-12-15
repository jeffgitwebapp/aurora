import type { Flag, UserStatus } from "../api/accessApi";

export const FLAGS: { id: Flag; label: string }[] = [
  { id: "manage_documents", label: "Enviar e editar documentos" },
  { id: "review_documents", label: "Revisar documentos" },
  { id: "publish_documents", label: "Publicar e ativar versões da base" },
  { id: "manage_access", label: "Gerenciar acessos" },
  { id: "view_audit_log", label: "Ver a auditoria" },
  { id: "report", label: "Área da relatora" },
];

export const flagLabel = (flag: Flag) =>
  FLAGS.find((item) => item.id === flag)?.label ?? flag;

export const STATUS_LABELS: Record<UserStatus, string> = {
  pending: "Aguardando primeiro acesso",
  active: "Ativo",
  disabled: "Desativado",
};
