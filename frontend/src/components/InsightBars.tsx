import type { ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Text, Tooltip, XAxis, YAxis } from "recharts";
import { useChartTheme, type ChartTheme } from "../lib/chartTheme";
import { ChartCard, type ChartCardProps } from "./ui/ChartCard";

type Series = { key: string; label: string; color: keyof ChartTheme["series"]; stack?: string };
const chartMargin = { left: 8, right: 16, top: 4, bottom: 4 };
const axisHeight = 30;
const categoryAxisWidth = 118;
const barGap = 3;

export function InsightBars({ rows, series, unit, control, formatValue, className = "", ...card }:
  Omit<ChartCardProps, "children" | "isEmpty" | "plotClassName" | "footer"> & {
  rows: Array<{ label: string; detail?: string } & Record<string, string | number | null | undefined>>;
  series: Series[];
  unit?: "%" | "ms";
  control?: ReactNode;
  formatValue?: (value: number) => string;
}) {
  const theme = useChartTheme();
  const tick = { fontSize: 11, fill: theme.tickFill };
  const format = formatValue ?? ((value: number) => `${value.toLocaleString(undefined, { maximumFractionDigits: 1 })}${unit === "ms" ? " ms" : unit ?? ""}`);
  const barsPerRow = Math.max(1, new Set(series.map(({ key, stack }) => stack ?? key)).size);
  const rowHeight = (256 - axisHeight - chartMargin.top - chartMargin.bottom) / Math.max(rows.length, 1);
  const barSize = Math.max(3, Math.min(16, Math.floor((rowHeight - 8 - barGap * (barsPerRow - 1)) / barsPerRow)));

  return (
    <ChartCard {...card} isEmpty={!rows.length} className={`min-w-0 ${className}`} plotClassName="h-64"
      footer={control && <div className="flex min-h-8 min-w-0 justify-end">{control}</div>}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} layout="vertical" accessibilityLayer barGap={barGap} margin={chartMargin}>
          <CartesianGrid stroke={theme.gridStroke} strokeDasharray="3 3" />
          <XAxis type="number" height={axisHeight} domain={unit === "%" ? [0, 100] : [0, "auto"]} allowDecimals={unit !== undefined || Boolean(formatValue)}
            tickFormatter={format} tick={tick} stroke={theme.axisStroke} />
          <YAxis type="category" dataKey="label" width={categoryAxisWidth} stroke={theme.axisStroke} interval={0}
            tick={({ x, y, payload }) => (
              <g>
                <title>{payload.value}</title>
                <Text className="recharts-cartesian-axis-tick-value" x={x} y={y} textAnchor="end" verticalAnchor="middle"
                  style={{ fontSize: 10 }} fill={theme.tickFill} width={categoryAxisWidth - 10} maxLines={1} breakAll>
                  {payload.value}
                </Text>
              </g>
            )} />
          <Tooltip formatter={(value) => typeof value === "number" ? format(value) : value}
            labelFormatter={(label, entries) => {
              const detail = entries[0]?.payload?.detail;
              return typeof detail === "string" ? `${label} · ${detail}` : label;
            }}
            contentStyle={theme.tooltipContentStyle} labelStyle={theme.tooltipLabelStyle}
            itemStyle={theme.tooltipItemStyle} cursor={{ fill: theme.cursorFill }} />
          {series.map(({ key, label, color, stack }, index) => (
            <Bar key={key} dataKey={key} name={label} fill={theme.series[color]} stackId={stack}
              barSize={barSize} radius={stack && series[index + 1]?.stack === stack ? 0 : [0, 4, 4, 0]} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </ChartCard>
  );
}
