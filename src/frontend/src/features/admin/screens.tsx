/**
 * Telas da área /admin por nome de tela do backend. Cada tela consulta a própria rota;
 * se o acesso não permitir, mostra o texto do 403 do backend (GR-03).
 */

import type { ComponentType } from "react";

import { AccessScreen } from "./access/AccessScreen";
import type { Screen } from "./api/sessionApi";
import { AuditScreen } from "./audit/AuditScreen";
import { DocumentsScreen } from "./documents/DocumentsScreen";
import { PublicationScreen } from "./publication/PublicationScreen";

export const ADMIN_SCREENS: Record<Screen, ComponentType> = {
  documents: DocumentsScreen,
  publication: PublicationScreen,
  access: AccessScreen,
  audit: AuditScreen,
};
