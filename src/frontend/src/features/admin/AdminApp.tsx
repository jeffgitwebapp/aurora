import { useEffect, useRef, type ComponentType } from "react";

import {
  AdminSessionProvider,
  useAdminSession,
  useStaff,
} from "./AdminSession";
import {
  ADMIN_PREFIX,
  LOGIN_PATH,
  PASSWORD_PATH,
  SCREEN_LABELS,
  SCREEN_PATHS,
  navigate,
  screenForPath,
  useAdminPath,
} from "./adminRouter";
import type { Screen } from "./api/sessionApi";
import { ChangePasswordPage } from "./ChangePasswordPage";
import { AdminLink, Notice, PageTitle } from "./components";
import { SignInPage } from "./SignInPage";

/**
 * Área da equipe em /admin: árvore própria, sem a camuflagem das telas das usuárias
 * (sem Saída Rápida, sem receitas) e sem link a partir delas (GR-05). O menu vem
 * de GET /api/access/me; quem decide cada permissão é o backend (GR-03).
 */
export function AdminApp({
  screens,
}: {
  screens: Record<Screen, ComponentType>;
}) {
  useEffect(() => {
    document.title = "Painel";
    document.body.classList.add("admin-mode");
    const robots = document.createElement("meta");
    robots.name = "robots";
    robots.content = "noindex, nofollow";
    document.head.appendChild(robots);
    return () => {
      document.body.classList.remove("admin-mode");
      robots.remove();
    };
  }, []);

  return (
    <AdminSessionProvider>
      <AdminRoutes screens={screens} />
    </AdminSessionProvider>
  );
}

function AdminRoutes({ screens }: { screens: Record<Screen, ComponentType> }) {
  const { identity } = useAdminSession();
  const path = useAdminPath();
  const requested = useRef<string | null>(null);

  const signedIn = identity !== null;
  const mustChange = identity?.mustChangePassword ?? false;

  useEffect(() => {
    if (!signedIn) {
      if (path !== LOGIN_PATH) {
        requested.current = path;
        navigate(LOGIN_PATH, { replace: true });
      }
      return;
    }
    if (mustChange) {
      if (path !== PASSWORD_PATH) {
        navigate(PASSWORD_PATH, { replace: true });
      }
      return;
    }
    if (path === LOGIN_PATH) {
      const target = requested.current;
      requested.current = null;
      navigate(target && target !== LOGIN_PATH ? target : ADMIN_PREFIX, {
        replace: true,
      });
    }
  }, [signedIn, mustChange, path]);

  if (!signedIn) {
    return <SignInPage />;
  }
  return <AdminLayout path={path} screens={screens} />;
}

function AdminLayout({
  path,
  screens,
}: {
  path: string;
  screens: Record<Screen, ComponentType>;
}) {
  const { identity, leave, refresh } = useStaff();
  const screen = screenForPath(path);

  // Flags lidas de novo a cada troca de tela: o menu acompanha mudanças de acesso.
  useEffect(() => {
    void refresh();
  }, [path, refresh]);

  useEffect(() => {
    if (
      path === ADMIN_PREFIX &&
      !identity.mustChangePassword &&
      identity.screens.length
    ) {
      navigate(SCREEN_PATHS[identity.screens[0]], { replace: true });
    }
  }, [path, identity]);

  let content;
  if (identity.mustChangePassword || path === PASSWORD_PATH) {
    content = (
      <ChangePasswordPage
        onDone={() => navigate(ADMIN_PREFIX, { replace: true })}
      />
    );
  } else if (screen) {
    const Component = screens[screen];
    // Rota sem a tela no menu também abre: o texto do 403 vem do backend.
    content = <Component key={screen} />;
  } else if (path === ADMIN_PREFIX || path === LOGIN_PATH) {
    content = (
      <main className="admin__main">
        <PageTitle>Painel</PageTitle>
        {identity.notice && <Notice>{identity.notice}</Notice>}
      </main>
    );
  } else {
    content = (
      <main className="admin__main">
        <PageTitle>Página não encontrada</PageTitle>
        <p>
          <AdminLink to={ADMIN_PREFIX}>Voltar ao painel</AdminLink>
        </p>
      </main>
    );
  }

  return (
    <div className="admin">
      <header className="admin__header">
        <span className="admin__brand">Painel</span>
        {!identity.mustChangePassword && identity.screens.length > 0 && (
          <nav className="admin__nav" aria-label="Telas">
            {identity.screens.map((item) => (
              <AdminLink
                key={item}
                to={SCREEN_PATHS[item]}
                current={screen === item}
                className="admin__nav-link"
              >
                {SCREEN_LABELS[item]}
              </AdminLink>
            ))}
          </nav>
        )}
        <div className="admin__account">
          <span className="admin__who">
            {identity.login}
            <span className="admin__profile"> · {identity.profileName}</span>
          </span>
          {!identity.mustChangePassword && (
            <AdminLink
              to={PASSWORD_PATH}
              current={path === PASSWORD_PATH}
              className="admin__nav-link"
            >
              Trocar senha
            </AdminLink>
          )}
          <button
            className="admin-button admin-button--quiet"
            type="button"
            onClick={() => leave()}
          >
            Sair
          </button>
        </div>
      </header>
      {content}
    </div>
  );
}
