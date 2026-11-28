import { useEffect, useState, type CSSProperties } from "react";
import {
  getResolvedColorScheme,
  subscribeColorScheme,
  type ResolvedColorScheme,
} from "./theme";

export interface ChartTheme {
  scheme: ResolvedColorScheme;
  isDark: boolean;
  gridStroke: string;
  axisStroke: string;
  tickFill: string;
  cursorFill: string;
  tooltipContentStyle: CSSProperties;
  tooltipLabelStyle: CSSProperties;
  tooltipItemStyle: CSSProperties;
  series: {
    indigo: string;
    indigoSoft: string;
    emerald: string;
    amber: string;
    sky: string;
    rose: string;
    slate: string;
  };
  areaFill: {
    indigo: string;
    emerald: string;
    amber: string;
    sky: string;
    rose: string;
  };
}

const LIGHT_CHART_THEME: ChartTheme = {
  scheme: "light",
  isDark: false,
  gridStroke: "#e2e8f0",
  axisStroke: "#94a3b8",
  tickFill: "#64748b",
  cursorFill: "rgba(99, 102, 241, 0.08)",
  tooltipContentStyle: {
    backgroundColor: "#ffffff",
    border: "1px solid #e2e8f0",
    borderRadius: "0.5rem",
    color: "#0f172a",
    fontSize: "12px",
    boxShadow: "0 4px 12px rgba(15, 23, 42, 0.08)",
  },
  tooltipLabelStyle: {
    color: "#0f172a",
    fontWeight: 600,
    marginBottom: "2px",
  },
  tooltipItemStyle: {
    color: "#334155",
  },
  series: {
    indigo: "#4f46e5",
    indigoSoft: "#6366f1",
    emerald: "#10b981",
    amber: "#f59e0b",
    sky: "#0ea5e9",
    rose: "#e11d48",
    slate: "#94a3b8",
  },
  areaFill: {
    indigo: "#e0e7ff",
    emerald: "#d1fae5",
    amber: "#fef3c7",
    sky: "#e0f2fe",
    rose: "#ffe4e6",
  },
};

const DARK_CHART_THEME: ChartTheme = {
  scheme: "dark",
  isDark: true,
  gridStroke: "#1e293b",
  axisStroke: "#475569",
  tickFill: "#94a3b8",
  cursorFill: "rgba(129, 140, 248, 0.14)",
  tooltipContentStyle: {
    backgroundColor: "#0f172a",
    border: "1px solid #334155",
    borderRadius: "0.5rem",
    color: "#f8fafc",
    fontSize: "12px",
    boxShadow: "0 8px 20px rgba(0, 0, 0, 0.45)",
  },
  tooltipLabelStyle: {
    color: "#f8fafc",
    fontWeight: 600,
    marginBottom: "2px",
  },
  tooltipItemStyle: {
    color: "#cbd5e1",
  },
  series: {
    indigo: "#818cf8",
    indigoSoft: "#6366f1",
    emerald: "#34d399",
    amber: "#fbbf24",
    sky: "#38bdf8",
    rose: "#fb7185",
    slate: "#64748b",
  },
  areaFill: {
    indigo: "rgba(129, 140, 248, 0.24)",
    emerald: "rgba(52, 211, 153, 0.20)",
    amber: "rgba(251, 191, 36, 0.20)",
    sky: "rgba(56, 189, 248, 0.20)",
    rose: "rgba(251, 113, 133, 0.20)",
  },
};

export function useChartTheme(): ChartTheme {
  const [scheme, setScheme] = useState<ResolvedColorScheme>(() => getResolvedColorScheme());

  useEffect(() => {
    return subscribeColorScheme(setScheme);
  }, []);

  return scheme === "dark" ? DARK_CHART_THEME : LIGHT_CHART_THEME;
}
