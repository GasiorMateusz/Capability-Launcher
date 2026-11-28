import type { BuildStatus, RunStatus } from "../models";

export interface StatusBadgeProps {
  status: BuildStatus | RunStatus;
  live?: boolean;
}

export function StatusBadge({ status, live = true }: StatusBadgeProps) {
  return (
    <span
      className={`status-badge status-${status}`}
      aria-live={live ? "polite" : undefined}
      aria-atomic={live ? "true" : undefined}
    >
      {status}
    </span>
  );
}
