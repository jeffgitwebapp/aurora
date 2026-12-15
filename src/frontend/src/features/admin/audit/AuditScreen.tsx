import { useCallback, useEffect, useState } from "react";

import { useStaff } from "../AdminSession";
import {
  listAuditEvents,
  PAGE_SIZE,
  type AuditAction,
  type AuditEvent,
} from "../api/auditApi";
import { ErrorMessage, PageTitle } from "../components";
import { formatDate } from "../documents/labels";
import {
  ACTION_LABELS,
  OUTCOME_LABELS,
  TARGET_LABELS,
  formatDetail,
} from "./labels";

/** /admin/auditoria: quem fez o quê e quando (só metadados). Flag view_audit_log. */
export function AuditScreen() {
  const { token, handleError } = useStaff();
  const [action, setAction] = useState("");
  const [actorId, setActorId] = useState("");
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Pessoas vistas nos eventos: o filtro por pessoa não depende da tela de Acessos.
  const [actors, setActors] = useState<Map<string, string>>(new Map());

  const fetchPage = useCallback(
    async (before?: string) => {
      setLoading(true);
      setError(null);
      try {
        const page = await listAuditEvents(token, { action, actorId, before });
        setEvents((current) => {
          const previous = before ? (current ?? []) : [];
          const seen = new Set(previous.map((event) => event.id));
          return [...previous, ...page.filter((event) => !seen.has(event.id))];
        });
        setHasMore(page.length === PAGE_SIZE);
        setActors((current) => {
          const next = new Map(current);
          for (const event of page) {
            if (event.actor_id && event.actor_login) {
              next.set(event.actor_id, event.actor_login);
            }
          }
          return next.size === current.size ? current : next;
        });
      } catch (caught) {
        setError(handleError(caught));
      } finally {
        setLoading(false);
      }
    },
    [token, action, actorId, handleError],
  );

  useEffect(() => {
    void fetchPage();
  }, [fetchPage]);

  const last = events && events.length > 0 ? events[events.length - 1] : null;

  return (
    <main className="admin__main">
      <PageTitle>Auditoria</PageTitle>
      <p className="admin__hint">
        Registro de entradas, mudanças de acesso, documentos e versões. Guarda
        só quem, o quê e quando: nunca senhas nem o texto dos documentos.
      </p>

      {!(events === null && error) && (
        <div className="admin-toolbar admin-filters">
          <label className="admin-form__field">
            <span>Ação</span>
            <select
              value={action}
              onChange={(event) => setAction(event.target.value)}
            >
              <option value="">Todas</option>
              {(Object.keys(ACTION_LABELS) as AuditAction[]).map((key) => (
                <option key={key} value={key}>
                  {ACTION_LABELS[key]}
                </option>
              ))}
            </select>
          </label>
          <label className="admin-form__field">
            <span>Pessoa</span>
            <select
              value={actorId}
              onChange={(event) => setActorId(event.target.value)}
            >
              <option value="">Todas</option>
              {[...actors.entries()]
                .sort((a, b) => a[1].localeCompare(b[1]))
                .map(([id, login]) => (
                  <option key={id} value={id}>
                    {login}
                  </option>
                ))}
            </select>
          </label>
        </div>
      )}

      <ErrorMessage message={error} />
      <p className="admin__hint" aria-live="polite">
        {events === null
          ? error
            ? ""
            : "Carregando…"
          : events.length === 0
            ? "Nenhum evento com esses filtros."
            : `${events.length} eventos${hasMore ? " (há mais)" : ""}.`}
      </p>

      {events && events.length > 0 && (
        <ol className="admin-chunks">
          {events.map((event) => (
            <li key={event.id} className="admin-chunk">
              <p className="admin-chunk__head">
                <strong>{ACTION_LABELS[event.action] ?? event.action}</strong>
                {event.outcome !== "success" && (
                  <span className="admin-badge admin-badge--failed">
                    {" "}
                    {OUTCOME_LABELS[event.outcome]}
                  </span>
                )}
                <span className="admin__hint"> · {formatDate(event.at)}</span>
              </p>
              <p>
                {event.actor_login ?? "Sistema ou pessoa não identificada"}
                {event.target_type && (
                  <span className="admin__hint">
                    {" → "}
                    {TARGET_LABELS[event.target_type] ?? event.target_type}{" "}
                    <span className="admin-break">{event.target_id}</span>
                  </span>
                )}
              </p>
              {Object.keys(event.details).length > 0 && (
                <dl className="admin-details">
                  {Object.entries(event.details).map(([key, value]) => (
                    <div key={key}>
                      <dt>{key}</dt>
                      <dd>{formatDetail(value)}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </li>
          ))}
        </ol>
      )}

      {hasMore && last && (
        <div className="admin-actions">
          <button
            className="admin-button admin-button--quiet"
            type="button"
            disabled={loading}
            onClick={() => void fetchPage(last.at)}
          >
            {loading ? "Carregando…" : "Carregar mais"}
          </button>
        </div>
      )}
    </main>
  );
}
