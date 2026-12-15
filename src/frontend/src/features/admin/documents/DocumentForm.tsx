import { useEffect, useRef, useState, type FormEvent } from "react";

import { useStaff } from "../AdminSession";
import {
  updateDocument,
  uploadDocument,
  type DocumentFields,
  type KnowledgeDocument,
} from "../api/documentsApi";
import { ErrorMessage } from "../components";
import { ACCEPTED_FILES, DOCUMENT_TYPES, MAX_FILE_BYTES } from "./labels";

const EMPTY: DocumentFields = {
  title: "",
  document_type: "guia-oficial",
  publisher: "",
  year: String(new Date().getFullYear()),
  url: "",
  document_version: "",
  internal: false,
};

function fieldsOf(document: KnowledgeDocument): DocumentFields {
  return {
    title: document.title,
    document_type: document.document_type,
    publisher: document.publisher,
    year: String(document.year),
    url: document.url,
    document_version: document.document_version,
    internal: document.internal,
  };
}

/**
 * Envio (documento novo) ou edição (metadados e/ou arquivo novo). As regras são
 * conferidas no backend; aqui só o tamanho do arquivo, para não enviar à toa.
 */
export function DocumentForm({
  document,
  onSaved,
  onCancel,
}: {
  document?: KnowledgeDocument;
  onSaved: (document: KnowledgeDocument) => void;
  onCancel: () => void;
}) {
  const { token, handleError } = useStaff();
  const editing = document !== undefined;
  const original = editing ? fieldsOf(document) : EMPTY;
  const [fields, setFields] = useState<DocumentFields>(original);
  const [sourceId, setSourceId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const fileInput = useRef<HTMLInputElement | null>(null);
  const heading = useRef<HTMLHeadingElement | null>(null);
  // O botão que abriu o formulário some; o foco vai para o título do formulário.
  useEffect(() => heading.current?.focus(), []);

  const set = <K extends keyof DocumentFields>(
    key: K,
    value: DocumentFields[K],
  ) => setFields((current) => ({ ...current, [key]: value }));

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (file && file.size > MAX_FILE_BYTES) {
      setError("O arquivo passa de 20 MB.");
      return;
    }
    if (!editing && !file) {
      setError("Escolha o arquivo do documento.");
      fileInput.current?.focus();
      return;
    }
    const changes: Partial<DocumentFields> = {};
    for (const key of Object.keys(fields) as (keyof DocumentFields)[]) {
      if (!editing || fields[key] !== original[key]) {
        (changes as Record<string, unknown>)[key] = fields[key];
      }
    }
    if (editing && !file && Object.keys(changes).length === 0) {
      setError("Nada foi alterado.");
      return;
    }
    setSending(true);
    setError(null);
    try {
      const saved = editing
        ? await updateDocument(token, document.id, changes, file)
        : await uploadDocument(token, sourceId, fields, file as File);
      onSaved(saved);
    } catch (caught) {
      setError(handleError(caught));
      setSending(false);
    }
  };

  const idPrefix = editing ? `edit-${document.id}` : "upload";
  return (
    <form className="admin-form admin-panel" onSubmit={submit} noValidate>
      <h2 className="admin-panel__title" tabIndex={-1} ref={heading}>
        {editing ? "Editar documento" : "Enviar documento"}
      </h2>
      {editing && (
        <p className="admin__hint">
          Salvar cria uma nova versão do texto: o documento volta para revisão e
          é processado de novo. O arquivo anterior fica guardado.
        </p>
      )}
      <label className="admin-form__field">
        <span>{editing ? "Arquivo novo (opcional)" : "Arquivo"}</span>
        <input
          ref={fileInput}
          type="file"
          accept={ACCEPTED_FILES}
          aria-describedby={`${idPrefix}-file-hint`}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </label>
      <p className="admin-form__hint" id={`${idPrefix}-file-hint`}>
        PDF com texto, Word (.docx), texto (.txt) ou Markdown (.md), até 20 MB.
      </p>
      {!editing && (
        <>
          <label className="admin-form__field">
            <span>Identificador da fonte</span>
            <input
              value={sourceId}
              onChange={(event) => setSourceId(event.target.value)}
              aria-describedby="upload-source-hint"
              maxLength={80}
              autoCapitalize="none"
              spellCheck={false}
            />
          </label>
          <p className="admin-form__hint" id="upload-source-hint">
            Ex.: lei-11340-2006. Letras minúsculas sem acento, números e hífen;
            não muda depois.
          </p>
        </>
      )}
      <label className="admin-form__field">
        <span>Título</span>
        <input
          value={fields.title}
          onChange={(event) => set("title", event.target.value)}
          maxLength={300}
        />
      </label>
      <label className="admin-form__field">
        <span>Tipo</span>
        <select
          value={fields.document_type}
          onChange={(event) => set("document_type", event.target.value)}
        >
          {DOCUMENT_TYPES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="admin-form__field">
        <span>Órgão ou autoria</span>
        <input
          value={fields.publisher}
          onChange={(event) => set("publisher", event.target.value)}
          maxLength={300}
        />
      </label>
      <div className="admin-form__row">
        <label className="admin-form__field">
          <span>Ano</span>
          <input
            inputMode="numeric"
            value={fields.year}
            onChange={(event) => set("year", event.target.value)}
            maxLength={4}
          />
        </label>
        <label className="admin-form__field">
          <span>Versão ou data do texto</span>
          <input
            value={fields.document_version}
            onChange={(event) => set("document_version", event.target.value)}
            maxLength={300}
          />
        </label>
      </div>
      <label className="admin-form__field">
        <span>URL ou referência da fonte</span>
        <input
          value={fields.url}
          onChange={(event) => set("url", event.target.value)}
          maxLength={1000}
          inputMode="url"
        />
      </label>
      <label className="admin-form__check">
        <input
          type="checkbox"
          checked={fields.internal}
          onChange={(event) => set("internal", event.target.checked)}
        />
        <span>
          Uso interno: fica guardado na base, mas o chat não busca nem cita este
          documento
        </span>
      </label>
      <ErrorMessage message={error} />
      <div className="admin-actions">
        <button className="admin-button" type="submit" disabled={sending}>
          {sending ? "Enviando…" : editing ? "Salvar alterações" : "Enviar"}
        </button>
        <button
          className="admin-button admin-button--quiet"
          type="button"
          onClick={onCancel}
          disabled={sending}
        >
          Cancelar
        </button>
      </div>
    </form>
  );
}
