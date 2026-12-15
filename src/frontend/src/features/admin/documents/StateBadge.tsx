import type { KnowledgeDocument } from "../api/documentsApi";
import { STATE_LABELS } from "./labels";

export function StateBadge({ document }: { document: KnowledgeDocument }) {
  return (
    <span className={`admin-badge admin-badge--${document.state}`}>
      {STATE_LABELS[document.state]}
    </span>
  );
}
