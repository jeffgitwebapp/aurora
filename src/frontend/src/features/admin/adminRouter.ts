/** Roteador mínimo da área /admin (History API); as telas das usuárias não usam URL. */

import { useEffect, useState } from "react";

import type { Screen } from "./api/sessionApi";

export const ADMIN_PREFIX = "/admin";
export const LOGIN_PATH = "/admin/entrar";
export const PASSWORD_PATH = "/admin/trocar-senha";

export const SCREEN_PATHS: Record<Screen, string> = {
  documents: "/admin/documentos",
  publication: "/admin/publicacao",
  access: "/admin/acessos",
  audit: "/admin/auditoria",
};

export const SCREEN_LABELS: Record<Screen, string> = {
  documents: "Documentos",
  publication: "Publicação",
  access: "Acessos",
  audit: "Auditoria",
};

const NAVIGATION_EVENT = "aurora:admin-navigation";

export function isAdminPath(pathname: string): boolean {
  return pathname === ADMIN_PREFIX || pathname.startsWith(`${ADMIN_PREFIX}/`);
}

/** Caminho sem barra final; `/admin/` vira `/admin`. */
function normalize(pathname: string): string {
  return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
}

export function navigate(path: string, { replace = false } = {}): void {
  if (normalize(window.location.pathname) === path && !window.location.search) {
    return;
  }
  if (replace) {
    window.history.replaceState(null, "", path);
  } else {
    window.history.pushState(null, "", path);
  }
  window.dispatchEvent(new Event(NAVIGATION_EVENT));
}

export function useAdminPath(): string {
  const [path, setPath] = useState(() => normalize(window.location.pathname));
  useEffect(() => {
    const update = () => setPath(normalize(window.location.pathname));
    window.addEventListener("popstate", update);
    window.addEventListener(NAVIGATION_EVENT, update);
    return () => {
      window.removeEventListener("popstate", update);
      window.removeEventListener(NAVIGATION_EVENT, update);
    };
  }, []);
  return path;
}

export function screenForPath(path: string): Screen | null {
  // Subcaminhos ficam na mesma tela (ex.: /admin/documentos/<id>).
  const entry = Object.entries(SCREEN_PATHS).find(
    ([, screenPath]) =>
      path === screenPath || path.startsWith(`${screenPath}/`),
  );
  return entry ? (entry[0] as Screen) : null;
}
