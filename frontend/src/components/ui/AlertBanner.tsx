import type { ReactNode } from "react";

export type AlertVariant = "emerald" | "amber" | "rose" | "indigo" | "slate";

export interface AlertBannerProps {
  variant?: AlertVariant;
  icon?: ReactNode;
  title?: ReactNode;
  children: ReactNode;
  action?: ReactNode;
  className?: string;
}

export function AlertBanner({
  variant = "indigo",
  icon,
  title,
  children,
  action,
  className = "",
}: AlertBannerProps) {
  return (
    <div
      data-variant={variant}
      className={`metis-alert flex items-start gap-3 rounded-xl border p-4 text-xs ${className}`.trim()}
    >
      {icon && <span className="metis-alert-icon mt-0.5 shrink-0">{icon}</span>}
      <div className="min-w-0 flex-1">
        {title && <div className="metis-alert-title font-semibold">{title}</div>}
        <div className={title ? "mt-0.5" : ""}>{children}</div>
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}
