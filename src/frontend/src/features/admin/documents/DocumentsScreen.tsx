import { useCallback, useEffect, useState } from "react";

import { useStaff } from "../AdminSession";
import { SCREEN_PATHS, useAdminPath } from "../adminRouter";
import { listDocuments, type KnowledgeDocument } from "../api/documentsApi";
import { AdminLink, ErrorMessage, Notice, PageTitle } from "../components";
import { DocumentDetailView } from "./DocumentDetailView";
import { DocumentForm } from "./DocumentForm";
import { REVIEW_LABELS, formatDate, typeLabel } from "./labels";
import { StateBadge } from "./StateBadge";
import { usePolling } from "./usePolling";

const BASE = SCREEN_PATHS.documents;

/** /admin/documentos (lista e envio) e /admin/documentos/<id> (detalhe). */
export function DocumentsScreen() {
  const path = useAdminPath();
  const id = path.startsWith(`${BASE}/`)
    ? decodeURIComponent(path.slice(BASE.length + 1))
    : null;
  return id ? <DocumentDetailView key={id} id={id} /> : <DocumentList />;
}

function DocumentList() {
  const { token, identity, handleError } = useStaff();
  const canManage = identity.flags.includes("manage_documents");
  const [documents, setDocuments] = useState<KnowledgeDocument[] | null>(null);
  const [includeRemoved, setIncludeRemoved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [sent, setSent] = useState<string | null>(null);

  const load = useCallback(() => {
    listDocuments(token, includeRemoved)
      .then((items) => {
        setDocuments(items);
        setError(null);
      })
      .catch((caught) => setError(handleError(caught)));
  }, [token, includeRemoved, handleError]);

  useEffect(load, [load]);
  usePolling(
    documents?.some((item) => item.state === "processing") ?? false,
    load,
  );

  const counts = countByState(documents ?? []);

  return (
    <main className="admin__main">
      <PageTitle>Documentos</PageTitle>
      {canManage && !uploading && (
        <button
          className="admin-button"
          type="button"
          onClick={() => {
            setSent(null);
            setUploading(true);
          }}
        >
          Enviar documento
        </button>
      )}
      {uploading && (
        <DocumentForm
          onCancel={() => setUploading(false)}
          onSaved={(document) => {
            setUploading(false);
            setSent(
              `“${document.title}” enviado. O processamento roda em segundo plano.`,
            );
            load();
          }}
        />
      )}
      {sent && <Notice>{sent}</Notice>}
      <ErrorMessage message={error} />
      <div className="admin-toolbar">
        <p className="admin__hint" aria-live="polite">
          {documents === null
            ? "Carregando…"
            : `${documents.length} documentos · ${counts.processing} processando · ${counts.failed} com falha · ${counts.pending} aguardando revisão`}
        </p>
        <label className="admin-form__check">
          <input
            type="checkbox"
            checked={includeRemoved}
            onChange={(event) => setIncludeRemoved(event.target.checked)}
          />
          <span>Mostrar removidos</span>
        </label>
      </div>
      {documents && documents.length > 0 && (
        <div className="admin-table__wrap">
          <table className="admin-table">
            <caption className="visually-hidden">Documentos da base</caption>
            <thead>
              <tr>
                <th scope="col">Documento</th>
                <th scope="col">Tipo</th>
                <th scope="col">Estado</th>
                <th scope="col">Revisão</th>
                <th scope="col">Atualizado</th>
              </tr>
            </thead>
            <tbody>
              {documents.map((document) => (
                <tr key={document.id}>
                  <td data-label="Documento">
                    <div>
                      <AdminLink
                        to={`${BASE}/${encodeURIComponent(document.id)}`}
                      >
                        {document.title}
                      </AdminLink>
                      <span className="admin-table__sub">
                        {document.source_id}
                      </span>
                    </div>
                  </td>
                  <td data-label="Tipo">{typeLabel(document.document_type)}</td>
                  <td data-label="Estado">
                    <StateBadge document={document} />
                  </td>
                  <td data-label="Revisão">
                    <div>
                      {REVIEW_LABELS[document.review_status]}
                      <span className="admin-table__sub">
                        texto v{document.revision}
                      </span>
                    </div>
                  </td>
                  <td data-label="Atualizado">
                    {formatDate(document.updated_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {documents && documents.length === 0 && <p>Nenhum documento ainda.</p>}
    </main>
  );
}

function countByState(documents: KnowledgeDocument[]) {
  return {
    processing: documents.filter((item) => item.state === "processing").length,
    failed: documents.filter((item) => item.state === "failed").length,
    pending: documents.filter(
      (item) => item.state !== "removed" && item.review_status !== "approved",
    ).length,
  };
}
