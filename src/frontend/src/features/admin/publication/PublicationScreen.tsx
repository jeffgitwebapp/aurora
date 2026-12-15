import { useCallback, useEffect, useState } from "react";

import { useStaff } from "../AdminSession";
import { SCREEN_PATHS } from "../adminRouter";
import { AdminApiError } from "../api/adminApi";
import {
  activateVersion,
  blockersOf,
  getVersions,
  publishVersion,
  type Blocker,
  type VersionsOverview,
} from "../api/versionsApi";
import { AdminLink, ErrorMessage, Notice, PageTitle } from "../components";
import { formatDate } from "../documents/labels";

/** /admin/publicacao: versão ativa, o que falta no rascunho, publicar e voltar versão. */
export function PublicationScreen() {
  const { token, handleError } = useStaff();
  const [overview, setOverview] = useState<VersionsOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refused, setRefused] = useState<Blocker[]>([]);
  const [confirming, setConfirming] = useState<"publish" | string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    getVersions(token)
      .then((value) => {
        setOverview(value);
      })
      .catch((caught) => setError(handleError(caught)));
  }, [token, handleError]);

  useEffect(load, [load]);

  const run = async (
    action: () => Promise<{ id: string }>,
    done: (id: string) => string,
  ) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    setRefused([]);
    try {
      const version = await action();
      setNotice(done(version.id));
    } catch (caught) {
      setError(handleError(caught));
      if (caught instanceof AdminApiError) {
        setRefused(blockersOf(caught.payload));
      }
    } finally {
      setBusy(false);
      setConfirming(null);
      load();
    }
  };

  if (!overview) {
    return (
      <main className="admin__main">
        <PageTitle>Publicação</PageTitle>
        {error ? (
          <ErrorMessage message={error} />
        ) : (
          <p className="admin__hint">Carregando…</p>
        )}
      </main>
    );
  }

  const { draft, versions } = overview;
  const active = versions.find((version) => version.active) ?? null;
  const blockers = refused.length > 0 ? refused : draft.blockers;

  return (
    <main className="admin__main">
      <PageTitle>Publicação</PageTitle>
      {notice && <Notice>{notice}</Notice>}
      <ErrorMessage message={error} />

      <section className="admin-panel" aria-labelledby="active-title">
        <h2 className="admin-panel__title" id="active-title">
          Versão que o chat usa
        </h2>
        {active ? (
          <p>
            <strong>{active.id}</strong>, ativa desde{" "}
            {formatDate(overview.activated_at ?? active.published_at)}
            {" · "}
            {active.document_count} documentos · {active.chunk_count} trechos
          </p>
        ) : (
          <p>
            Nenhuma versão ativa. Enquanto isso, o chat avisa que a base ainda
            não está pronta.
          </p>
        )}
      </section>

      <section className="admin-panel" aria-labelledby="draft-title">
        <h2 className="admin-panel__title" id="draft-title">
          Rascunho
        </h2>
        <p>
          {draft.document_count} documentos no rascunho.{" "}
          {draft.ready
            ? "Todos processados e aprovados: pode publicar."
            : draft.document_count === 0
              ? "Não há o que publicar."
              : draft.blockers.length === 1
                ? "1 documento ainda impede a publicação."
                : `${draft.blockers.length} documentos ainda impedem a publicação.`}
        </p>
        {blockers.length > 0 && (
          <ul className="admin-blockers">
            {blockers.map((blocker) => (
              <li key={blocker.document_id}>
                <AdminLink
                  to={`${SCREEN_PATHS.documents}/${encodeURIComponent(blocker.document_id)}`}
                >
                  {blocker.title}
                </AdminLink>{" "}
                <span className="admin__hint">({blocker.source_id})</span>:{" "}
                {blocker.reason}
              </li>
            ))}
          </ul>
        )}
        {draft.ready && confirming !== "publish" && (
          <button
            className="admin-button"
            type="button"
            disabled={busy}
            onClick={() => setConfirming("publish")}
          >
            Publicar versão nova
          </button>
        )}
        {confirming === "publish" && (
          <Confirm
            text="A versão nova passa a ser usada pelo chat assim que a publicação terminar. A versão atual continua guardada e pode ser ativada de novo."
            action="Confirmar publicação"
            busy={busy}
            onConfirm={() =>
              run(
                () => publishVersion(token),
                (id) =>
                  `Versão ${id} publicada e ativa. O chat já usa esta versão.`,
              )
            }
            onCancel={() => setConfirming(null)}
          />
        )}
      </section>

      <section className="admin-section" aria-labelledby="versions-title">
        <h2 className="admin-panel__title" id="versions-title">
          Versões publicadas ({versions.length})
        </h2>
        {versions.length === 0 && (
          <p className="admin__hint">Nenhuma versão publicada ainda.</p>
        )}
        {versions.length > 0 && (
          <div className="admin-table__wrap">
            <table className="admin-table">
              <caption className="visually-hidden">Versões publicadas</caption>
              <thead>
                <tr>
                  <th scope="col">Versão</th>
                  <th scope="col">Publicada</th>
                  <th scope="col">Conteúdo</th>
                  <th scope="col">Situação</th>
                </tr>
              </thead>
              <tbody>
                {versions.map((version) => (
                  <tr key={version.id}>
                    <td data-label="Versão">
                      <div>
                        <strong>{version.id}</strong>
                        {version.demo && (
                          <span className="admin-table__sub">
                            importação inicial, sem revisão
                          </span>
                        )}
                      </div>
                    </td>
                    <td data-label="Publicada">
                      {formatDate(version.published_at)}
                    </td>
                    <td data-label="Conteúdo">
                      {version.document_count} documentos ·{" "}
                      {version.chunk_count} trechos
                    </td>
                    <td data-label="Situação">
                      {version.active ? (
                        <span className="admin-badge admin-badge--draft">
                          Ativa
                        </span>
                      ) : confirming === version.id ? (
                        <Confirm
                          text={`O chat passa a usar a ${version.id} no lugar da ${active?.id ?? "versão atual"}.`}
                          action={`Ativar ${version.id}`}
                          busy={busy}
                          onConfirm={() =>
                            run(
                              () => activateVersion(token, version.id),
                              (id) =>
                                `Versão ${id} ativa. O chat já usa esta versão.`,
                            )
                          }
                          onCancel={() => setConfirming(null)}
                        />
                      ) : (
                        <button
                          className="admin-button admin-button--quiet"
                          type="button"
                          disabled={busy}
                          onClick={() => setConfirming(version.id)}
                        >
                          Ativar esta versão
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}

function Confirm({
  text,
  action,
  busy,
  onConfirm,
  onCancel,
}: {
  text: string;
  action: string;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="admin-confirm" role="group" aria-label="Confirmação">
      <p>{text}</p>
      <div className="admin-actions">
        <button
          className="admin-button"
          type="button"
          disabled={busy}
          onClick={onConfirm}
        >
          {busy ? "Aguarde…" : action}
        </button>
        <button
          className="admin-button admin-button--quiet"
          type="button"
          disabled={busy}
          onClick={onCancel}
          autoFocus
        >
          Cancelar
        </button>
      </div>
    </div>
  );
}
