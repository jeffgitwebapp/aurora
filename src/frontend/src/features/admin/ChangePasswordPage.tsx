import { useState, type FormEvent } from "react";

import { useStaff } from "./AdminSession";
import { ErrorMessage, Notice, PageTitle } from "./components";

const PASSWORD_RULE = "Pelo menos 10 caracteres, com letras e números.";

/** Troca obrigatória (senha provisória) ou voluntária; a regra é conferida no backend. */
export function ChangePasswordPage({ onDone }: { onDone: () => void }) {
  const { identity, updatePassword, handleError } = useStaff();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const mandatory = identity.mustChangePassword;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!current || !next) {
      setError("Preencha a senha atual e a nova senha.");
      return;
    }
    if (next !== confirmation) {
      setError("A confirmação não é igual à nova senha.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await updatePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirmation("");
      setDone(true);
      if (mandatory) {
        onDone();
      }
    } catch (caught) {
      setError(handleError(caught));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="admin__main admin__main--narrow">
      <PageTitle>Trocar senha</PageTitle>
      {mandatory && identity.notice && <Notice>{identity.notice}</Notice>}
      {done && !mandatory && <Notice>Senha trocada.</Notice>}
      <form className="admin-form" onSubmit={submit} noValidate>
        <label className="admin-form__field">
          <span>Senha atual</span>
          <input
            type="password"
            autoComplete="current-password"
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
            maxLength={128}
          />
        </label>
        <label className="admin-form__field">
          <span>Nova senha</span>
          <input
            type="password"
            autoComplete="new-password"
            aria-describedby="password-rule"
            value={next}
            onChange={(event) => setNext(event.target.value)}
            maxLength={128}
          />
        </label>
        <p className="admin-form__hint" id="password-rule">
          {PASSWORD_RULE}
        </p>
        <label className="admin-form__field">
          <span>Confirme a nova senha</span>
          <input
            type="password"
            autoComplete="new-password"
            value={confirmation}
            onChange={(event) => setConfirmation(event.target.value)}
            maxLength={128}
          />
        </label>
        <ErrorMessage message={error} />
        <button className="admin-button" type="submit" disabled={submitting}>
          {submitting ? "Trocando…" : "Trocar senha"}
        </button>
      </form>
    </main>
  );
}
