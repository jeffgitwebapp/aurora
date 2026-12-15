import { request } from "./adminApi";

export type AuditAction =
  | "login"
  | "logout"
  | "password_changed"
  | "access_denied"
  | "user_created"
  | "user_updated"
  | "password_reset"
  | "profile_created"
  | "profile_updated"
  | "document_uploaded"
  | "document_updated"
  | "document_removed"
  | "document_reprocessed"
  | "document_downloaded"
  | "document_reviewed"
  | "version_published"
  | "version_activated"
  | "version_deleted";

export interface AuditEvent {
  id: string;
  at: string;
  action: AuditAction;
  outcome: "success" | "failed" | "denied";
  actor_id: string | null;
  actor_login: string | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, string | number | boolean | null | string[]>;
}

export const PAGE_SIZE = 50;

/** Mais recentes primeiro; `before` (data do último evento visto) traz a página seguinte. */
export function listAuditEvents(
  token: string,
  filters: { action?: string; actorId?: string; before?: string },
) {
  return request<AuditEvent[]>("/api/access/audit-log", {
    token,
    query: {
      limit: String(PAGE_SIZE),
      action: filters.action || undefined,
      actor_id: filters.actorId || undefined,
      before: filters.before,
    },
  });
}
