import { useState, type FormEvent } from "react";

import { useStaff } from "../AdminSession";
import { AdminApiError } from "../api/adminApi";
import {
  reviewDocument,
  type KnowledgeDocument,
  type ReviewDecision,
} from "../api/documentsApi";
import { ErrorMessage } from "../components";
import { REVIEW_LABELS } from "./labels";

const MAX_NOTE = 2000;

/**
 * Revisão de um documento pronto (flag review_documents). Vale para a versão do texto
 * que está na tela; quem decide se pode é o backend (409 com o motivo).
 */
export function ReviewPanel({
  document,
  onReviewed,
  onStale,
}: {
  document: KnowledgeDocument;
  onReviewed: (message: string) => void;
  /** 409: o documento mudou; a tela recarrega e mostra a versão atual. */
  onStale: () => void;
}) {
  const { token, handleError } = useStaff();
  const [decision, setDecision] = useState<ReviewDecision | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  if (document.state !== "draft") {
    return (
      <section className="admin-panel" aria-labelledby="review-title">
        <h2 className="admin-panel__title" id="review-title">
          Revisão
        </h2>
        <p className="admin__hint">
          {document.state === "processing"
            ? "A revisão fica disponível quando o processamento terminar."
            : document.state === "failed"
              ? "Documentos com falha não são revisados: precisam ser processados de novo."
              : "Documento removido."}
        </p>
      </section>
    );
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!decision) {
      setError("Escolha aprovar ou pedir alterações.");
      return;
    }
    if (decision === "changes_requested" && !note.trim()) {
      setError("Explique o que precisa mudar.");
      return;
    }
    setSending(true);
    setError(null);
    try {
      const reviewed = await reviewDocument(
        token,
        document.id,
        decision,
        document.revision,
        note,
      );
      setDecision(null);
      setNote("");
      onReviewed(
        `Revisão registrada: ${REVIEW_LABELS[reviewed.review_status].toLowerCase()}.`,
      );
    } catch (caught) {
      setError(handleError(caught));
      if (caught instanceof AdminApiError && caught.status === 409) {
        setDecision(null);
        onStale();
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <form className="admin-form admin-panel" onSubmit={submit} noValidate>
      <h2 className="admin-panel__title">
        Revisão do texto v{document.revision}
      </h2>
      <p className="admin__hint">
        Situação atual: {REVIEW_LABELS[document.review_status]}. Leia os trechos
        abaixo antes de decidir; a decisão vale só para esta versão do texto.
      </p>
      <fieldset className="admin-form__choices">
        <legend className="visually-hidden">Decisão</legend>
        <label className="admin-form__check">
          <input
            type="radio"
            name="decision"
            checked={decision === "approved"}
            onChange={() => setDecision("approved")}
          />
          <span>
            Aprovar: os trechos podem entrar na próxima versão publicada
          </span>
        </label>
        <label className="admin-form__check">
          <input
            type="radio"
            name="decision"
            checked={decision === "changes_requested"}
            onChange={() => setDecision("changes_requested")}
          />
          <span>Pedir alterações</span>
        </label>
      </fieldset>
      <label className="admin-form__field">
        <span>
          Observação
          {decision === "changes_requested" ? " (obrigatória)" : " (opcional)"}
        </span>
        <textarea
          rows={4}
          value={note}
          maxLength={MAX_NOTE}
          aria-describedby="review-note-hint"
          onChange={(event) => setNote(event.target.value)}
        />
      </label>
      <p className="admin-form__hint" id="review-note-hint">
        {note.length}/{MAX_NOTE} caracteres. A observação fica no documento e
        não vai para a auditoria.
      </p>
      <ErrorMessage message={error} />
      <button className="admin-button" type="submit" disabled={sending}>
        {sending ? "Registrando…" : "Registrar revisão"}
      </button>
    </form>
  );
}
