import { useCallback, useEffect, useState } from "react";

import { useStaff } from "../AdminSession";
import { SCREEN_PATHS } from "../adminRouter";
import {
  downloadOriginal,
  getDocument,
  removeDocument,
  reprocessDocument,
  type DocumentDetail,
} from "../api/documentsApi";
import { AdminLink, ErrorMessage, Notice, PageTitle } from "../components";
import { DocumentForm } from "./DocumentForm";
import { ReviewPanel } from "./ReviewPanel";
import { StateBadge } from "./StateBadge";
import { REVIEW_LABELS, formatDate, formatSize, typeLabel } from "./labels";
import { usePolling } from "./usePolling";

export function DocumentDetailView({ id }: { id: string }) {
  const { token, identity, handleError } = useStaff();
  const canManage = identity.flags.includes("manage_documents");
  const canReview = identity.flags.includes("review_documents");
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    getDocument(token, id)
      .then((value) => {
        setDetail(value);
        setError(null);
      })
      .catch((caught) => setError(handleError(caught)));
  }, [token, id, handleError]);

  useEffect(load, [load]);
  usePolling(detail?.document.state === "processing", load);

  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(done);
      load();
    } catch (caught) {
      setError(handleError(caught));
    } finally {
      setBusy(false);
      setConfirmRemove(false);
    }
  };

  const back = (
    <p className="admin-back">
      <AdminLink to={SCREEN_PATHS.documents}>← Documentos</AdminLink>
    </p>
  );

  if (!detail) {
    return (
      <main className="admin__main">
        {back}
        <PageTitle>Documento</PageTitle>
        {error ? (
          <ErrorMessage message={error} />
        ) : (
          <p className="admin__hint">Carregando…</p>
        )}
      </main>
    );
  }

  const { document, chunks } = detail;
  const removed = document.state === "removed";

  return (
    <main className="admin__main">
      {back}
      <PageTitle>{document.title}</PageTitle>
      {notice && <Notice>{notice}</Notice>}
      <ErrorMessage message={error} />

      <dl className="admin-facts">
        <div>
          <dt>Estado</dt>
          <dd>
            <StateBadge document={document} />
            {document.state === "processing" && (
              <span className="admin__hint"> atualiza sozinho</span>
            )}
          </dd>
        </div>
        {document.failure_reason && (
          <div className="admin-facts__wide">
            <dt>Motivo da falha</dt>
            <dd>{document.failure_reason}</dd>
          </div>
        )}
        <div>
          <dt>Revisão</dt>
          <dd>
            {REVIEW_LABELS[document.review_status]} · texto v{document.revision}
          </dd>
        </div>
        {document.review_note && (
          <div className="admin-facts__wide">
            <dt>Observação da revisão</dt>
            <dd className="admin-pre">{document.review_note}</dd>
          </div>
        )}
        <div>
          <dt>Identificador</dt>
          <dd>{document.source_id}</dd>
        </div>
        <div>
          <dt>Tipo</dt>
          <dd>{typeLabel(document.document_type)}</dd>
        </div>
        <div>
          <dt>Órgão ou autoria</dt>
          <dd>{document.publisher}</dd>
        </div>
        <div>
          <dt>Ano · versão do texto</dt>
          <dd>
            {document.year} · {document.document_version}
          </dd>
        </div>
        <div className="admin-facts__wide">
          <dt>Fonte</dt>
          <dd className="admin-break">{document.url}</dd>
        </div>
        <div>
          <dt>Arquivo</dt>
          <dd className="admin-break">
            {document.file_name} ({formatSize(document.file_size)})
          </dd>
        </div>
        <div>
          <dt>Uso</dt>
          <dd>
            {document.internal
              ? "Interno (não é buscado nem citado)"
              : "Fonte citável"}
          </dd>
        </div>
        <div>
          <dt>Enviado</dt>
          <dd>
            {formatDate(document.created_at)}
            {document.created_by === null && " · importação inicial"}
          </dd>
        </div>
        <div>
          <dt>Atualizado</dt>
          <dd>{formatDate(document.updated_at)}</dd>
        </div>
      </dl>

      <div className="admin-actions">
        <button
          className="admin-button admin-button--quiet"
          type="button"
          disabled={busy}
          onClick={() =>
            run(
              () => downloadOriginal(token, document),
              "Download do original iniciado.",
            )
          }
        >
          Baixar original
        </button>
        {canManage && !removed && !editing && (
          <button
            className="admin-button admin-button--quiet"
            type="button"
            disabled={busy || document.state === "processing"}
            onClick={() => setEditing(true)}
          >
            Editar
          </button>
        )}
        {canManage && document.state === "failed" && (
          <button
            className="admin-button admin-button--quiet"
            type="button"
            disabled={busy}
            onClick={() =>
              run(
                () => reprocessDocument(token, document.id),
                "Processamento reiniciado.",
              )
            }
          >
            Processar de novo
          </button>
        )}
        {canManage && !removed && !confirmRemove && (
          <button
            className="admin-button admin-button--quiet"
            type="button"
            disabled={busy}
            onClick={() => setConfirmRemove(true)}
          >
            Remover
          </button>
        )}
      </div>

      {confirmRemove && (
        <div
          className="admin-confirm"
          role="group"
          aria-label="Confirmar remoção"
        >
          <p>
            Remover tira o documento das próximas versões publicadas. As versões
            já publicadas não mudam, e o arquivo original continua guardado.
          </p>
          <div className="admin-actions">
            <button
              className="admin-button"
              type="button"
              disabled={busy}
              onClick={() =>
                run(
                  () => removeDocument(token, document.id),
                  "Documento removido.",
                )
              }
            >
              Confirmar remoção
            </button>
            <button
              className="admin-button admin-button--quiet"
              type="button"
              onClick={() => setConfirmRemove(false)}
              autoFocus
            >
              Cancelar
            </button>
          </div>
        </div>
      )}

      {editing && (
        <DocumentForm
          document={document}
          onCancel={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            setNotice(
              "Alterações salvas. O documento será processado de novo.",
            );
            load();
          }}
        />
      )}

      {canReview && !editing && (
        <ReviewPanel
          document={document}
          onReviewed={(message) => {
            setError(null);
            setNotice(message);
            load();
          }}
          onStale={load}
        />
      )}

      <section className="admin-section" aria-labelledby="chunks-title">
        <h2 className="admin-panel__title" id="chunks-title">
          Trechos do rascunho ({chunks.length})
        </h2>
        {chunks.length === 0 && (
          <p className="admin__hint">
            {document.state === "processing"
              ? "Os trechos aparecem quando o processamento terminar."
              : "Nenhum trecho."}
          </p>
        )}
        <ol className="admin-chunks">
          {chunks.map((chunk) => (
            <li key={chunk.id} className="admin-chunk">
              <p className="admin-chunk__head">
                <strong>{chunk.section || "Sem seção"}</strong>
                {chunk.locator && chunk.locator !== chunk.section && (
                  <span className="admin__hint"> · {chunk.locator}</span>
                )}
              </p>
              <p className="admin-pre">{chunk.citable_text}</p>
              {chunk.plain_summary &&
                chunk.plain_summary !== chunk.citable_text && (
                  <p className="admin-chunk__summary">
                    <span className="admin__hint">Resumo: </span>
                    {chunk.plain_summary}
                  </p>
                )}
              <p className="admin-table__sub">{chunk.id}</p>
            </li>
          ))}
        </ol>
      </section>
    </main>
  );
}
