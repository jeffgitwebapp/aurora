import { useEffect } from "react";

/** Chama `tick` a cada `intervalMs` enquanto `active` for verdadeiro (ex.: processando). */
export function usePolling(
  active: boolean,
  tick: () => void,
  intervalMs = 3000,
): void {
  useEffect(() => {
    if (!active) {
      return;
    }
    const timer = window.setInterval(tick, intervalMs);
    return () => window.clearInterval(timer);
  }, [active, tick, intervalMs]);
}
