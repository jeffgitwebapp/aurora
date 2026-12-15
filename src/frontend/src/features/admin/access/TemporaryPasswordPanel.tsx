import { useEffect, useRef, useState } from "react";

import type { TemporaryPassword } from "../api/accessApi";

/** A senha provisória aparece uma única vez; ao fechar, some da tela e da memória. */
export function TemporaryPasswordPanel({
  result,
  onClose,
}: {
  result: TemporaryPassword;
  onClose: () => void;
}) {
  const ref = useRef<HTMLElement | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => ref.current?.focus(), []);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(result.temporary_password);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <section
      className="admin-panel admin-secret"
      aria-labelledby="secret-title"
      tabIndex={-1}
      ref={ref}
    >
      <h2 className="admin-panel__title" id="secret-title">
        Senha provisória de {result.user.login}
      </h2>
      <p className="admin-secret__value">
        <code>{result.temporary_password}</code>
      </p>
      <p>{result.notice}</p>
      <div className="admin-actions">
        <button
          className="admin-button admin-button--quiet"
          type="button"
          onClick={copy}
        >
          {copied ? "Copiada" : "Copiar senha"}
        </button>
        <button className="admin-button" type="button" onClick={onClose}>
          Já anotei, fechar
        </button>
      </div>
    </section>
  );
}
