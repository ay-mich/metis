import type { ChartLegendItem } from "../../lib/chartLegend";

function LegendMarker({ item }: { item: ChartLegendItem }) {
  if (item.marker === "line") {
    return <span aria-hidden="true" className="w-3.5 shrink-0 border-t-2"
      style={{ borderTopColor: item.color, borderTopStyle: item.dashed ? "dashed" : "solid" }} />;
  }
  if (item.marker === "area") {
    return <span aria-hidden="true" className="h-2.5 w-3.5 shrink-0 rounded-sm border-t-2"
      style={{ borderTopColor: item.color, backgroundColor: item.fill ?? item.color }} />;
  }
  return <span aria-hidden="true" className={`h-2.5 w-2.5 shrink-0 ${item.marker === "dot" ? "rounded-full" : "rounded-[2px]"} ${item.swatchClassName ?? ""}`}
    style={{ backgroundColor: item.color }} />;
}

export function ChartLegend({ items, label = "Chart legend" }: { items: ChartLegendItem[]; label?: string }) {
  const groups = [
    { axis: "left", title: "Left axis" },
    { axis: "right", title: "Right axis" },
    { axis: undefined, title: undefined },
  ] as const;
  return (
    <div role="group" aria-label={label} className="flex min-w-0 flex-wrap items-start gap-x-5 gap-y-2 text-[11px] text-slate-600">
      {groups.map(({ axis, title }) => {
        const rows = items.filter((item) => item.axis === axis);
        if (rows.length === 0) return null;
        return (
          <div key={axis ?? "series"} role={title ? "group" : undefined} aria-label={title}
            className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
            {title && <span className="font-semibold text-slate-700">{title}</span>}
            <ul className="flex min-w-0 flex-wrap gap-x-3 gap-y-1">
              {rows.map((item) => (
                <li key={`${item.label}-${item.color ?? item.swatchClassName}-${item.marker}`} className="inline-flex items-center gap-1.5">
                  <LegendMarker item={item} />
                  {item.label}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
