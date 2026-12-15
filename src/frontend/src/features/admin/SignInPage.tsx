import { useState, type FormEvent } from "react";

import { useAdminSession } from "./AdminSession";
import { AdminApiError } from "./api/adminApi";
import { ErrorMessage, Notice, PageTitle } from "./components";

export function SignInPage() {
  const { enter, exitMessage } = useAdminSession();
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!login.trim() || !password) {
      setError("Informe o e-mail e a senha.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await enter(login.trim(), password);
    } catch (caught) {
      setPassword("");
      // 401 aqui é senha errada, não sessão encerrada: só mostra o texto do backend.
      setError(
        caught instanceof AdminApiError
          ? caught.message
          : "Algo deu errado. Tente de novo.",
      );
      setSubmitting(false);
    }
  };

  return (
    <main className="admin__main admin__main--narrow">
      <PageTitle>Entrar</PageTitle>
      {exitMessage && <Notice>{exitMessage}</Notice>}
      <form className="admin-form" onSubmit={submit} noValidate>
        <label className="admin-form__field">
          <span>E-mail</span>
          <input
            type="email"
            autoComplete="username"
            value={login}
            onChange={(event) => setLogin(event.target.value)}
            required
            maxLength={254}
          />
        </label>
        <label className="admin-form__field">
          <span>Senha</span>
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
            maxLength={128}
          />
        </label>
        <ErrorMessage message={error} />
        <button className="admin-button" type="submit" disabled={submitting}>
          {submitting ? "Entrando…" : "Entrar"}
        </button>
      </form>
    </main>
  );
}
