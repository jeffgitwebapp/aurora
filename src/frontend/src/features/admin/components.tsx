/** Peças comuns das telas da área /admin. */

import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";

import { navigate } from "./adminRouter";

/** Título da tela; recebe o foco ao abrir, para leitor de tela e teclado. */
export function PageTitle({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLHeadingElement | null>(null);
  useEffect(() => {
    ref.current?.focus();
  }, []);
  return (
    <h1 className="admin__title" tabIndex={-1} ref={ref}>
      {children}
    </h1>
  );
}

/** Erro devolvido pelo backend (ou de conexão), anunciado ao aparecer. */
export function ErrorMessage({ message }: { message: string | null }) {
  if (!message) {
    return null;
  }
  return (
    <p className="admin__error" role="alert">
      {message}
    </p>
  );
}

export function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="admin__notice" role="status">
      {children}
    </p>
  );
}

/** Link interno: muda a URL sem recarregar (a sessão vive só na memória). */
export function AdminLink({
  to,
  children,
  current = false,
  className,
}: {
  to: string;
  children: ReactNode;
  current?: boolean;
  className?: string;
}) {
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    event.preventDefault();
    navigate(to);
  };
  return (
    <a
      href={to}
      onClick={onClick}
      className={className}
      aria-current={current ? "page" : undefined}
    >
      {children}
    </a>
  );
}
