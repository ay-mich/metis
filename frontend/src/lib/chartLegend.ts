import { Children, isValidElement, type ReactNode } from "react";
import { Area, Bar, Line, ReferenceLine, YAxis } from "recharts";

type AxisSide = "left" | "right";
type Marker = "bar" | "line" | "area" | "dot";

export interface ChartLegendItem {
  label: string;
  color?: string;
  swatchClassName?: string;
  marker: Marker;
  fill?: string;
  dashed?: boolean;
  axis?: AxisSide;
}

interface PlotProps {
  children?: ReactNode;
  orientation?: AxisSide;
  yAxisId?: string | number;
  name?: string;
  label?: string | { value?: string | number };
  y?: number;
  stroke?: string;
  fill?: string;
  strokeDasharray?: string | number;
  dot?: boolean | { fill?: string; stroke?: string };
  legendType?: string;
  hide?: boolean;
}

/** Use the actual plotted styles and axis assignments so the legend stays in sync. */
export function chartLegendItems(children: ReactNode): ChartLegendItem[] {
  const axes = new Map<string | number, AxisSide>();
  const series: Array<ChartLegendItem & { axisId?: string | number }> = [];
  function visit(nodes: ReactNode) {
    Children.forEach(nodes, (node) => {
      if (!isValidElement<PlotProps>(node)) return;
      const { props, type } = node;
      if (type === YAxis && !props.hide) {
        axes.set(props.yAxisId ?? 0, props.orientation ?? "left");
        return;
      }
      if (!props.hide && props.legendType !== "none") {
        const reference = type === ReferenceLine;
        const marker = type === Bar ? "bar" : type === Area ? "area"
          : type === Line && props.stroke === "transparent" ? "dot"
          : type === Line || reference ? "line" : undefined;
        const label = reference
          ? (typeof props.label === "object" ? props.label.value : props.label)
          : props.name;
        const color = marker === "bar" ? props.fill : marker === "dot" && typeof props.dot === "object"
          ? props.dot.fill ?? props.dot.stroke : props.stroke;
        if (marker && label && color) {
          series.push({
            label: String(label), color, marker, fill: props.fill, dashed: Boolean(props.strokeDasharray),
            axisId: reference && props.y === undefined ? undefined : props.yAxisId ?? 0,
          });
        }
      }
      if (props.children) visit(props.children);
    });
  }
  visit(children);
  const dualAxis = new Set(axes.values()).size > 1;
  return series.map(({ axisId, ...item }) => ({
    ...item, axis: dualAxis && axisId !== undefined ? axes.get(axisId) : undefined,
  }));
}

