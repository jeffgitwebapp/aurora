import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./app/App";
import { AdminApp } from "./features/admin/AdminApp";
import { isAdminPath } from "./features/admin/adminRouter";
import { ADMIN_SCREENS } from "./features/admin/screens";

const container = document.getElementById("root");

if (!container) {
  throw new Error("Elemento raiz #root não encontrado em index.html.");
}

// A área da equipe abre em /admin; a página inicial tem só o link discreto "Equipe" no rodapé (GR-05).
createRoot(container).render(
  <StrictMode>
    {isAdminPath(window.location.pathname) ? <AdminApp screens={ADMIN_SCREENS} /> : <App />}
  </StrictMode>,
);
