import type { ChartLegendItem } from "./chartLegend.ts";
import { downloadBlob } from "./csv.ts";
import { getResolvedColorScheme, type ResolvedColorScheme } from "./theme.ts";

export interface ChartPngThemeColors {
  background: string;
  title: string;
  subtitle: string;
  legendText: string;
}

const SVG_STYLE_PROPS = [
  "fontFamily",
  "fontSize",
  "fontWeight",
  "fontStyle",
  "fill",
  "fillOpacity",
  "stroke",
  "strokeWidth",
  "strokeDasharray",
  "strokeLinecap",
  "strokeLinejoin",
  "strokeOpacity",
  "opacity",
  "textAnchor",
  "dominantBaseline",
  "visibility",
  "display",
] as const;

export function slugifyExportFilename(title: string, extension?: "png" | "csv"): string {
  const base = title
    .toLowerCase()
    .replace(/\.(png|csv)$/i, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "") || "chart";
  return extension ? `${base}.${extension}` : base;
}

export function getChartPngThemeColors(
  scheme: ResolvedColorScheme,
  cardBackground?: string
): ChartPngThemeColors {
  const hasOpaqueBg =
    Boolean(cardBackground) &&
    cardBackground !== "transparent" &&
    cardBackground !== "rgba(0, 0, 0, 0)";
  if (scheme === "dark") {
    return {
      background: hasOpaqueBg ? cardBackground! : "#121a29",
      title: "#f8fafc",
      subtitle: "#94a3b8",
      legendText: "#cbd5e1",
    };
  }
  return {
    background: hasOpaqueBg ? cardBackground! : "#ffffff",
    title: "#0f172a",
    subtitle: "#64748b",
    legendText: "#475569",
  };
}

export function findChartSvg(container: HTMLElement | null): SVGSVGElement | null {
  if (!container) return null;
  const rechartsSvg = container.querySelector<SVGSVGElement>("svg.recharts-surface");
  if (rechartsSvg) return rechartsSvg;

  let best: SVGSVGElement | null = null;
  let bestArea = 0;
  for (const candidate of container.querySelectorAll<SVGSVGElement>("svg")) {
    const rect = candidate.getBoundingClientRect();
    const area = rect.width * rect.height;
    if (rect.width >= 40 && rect.height >= 40 && area > bestArea) {
      best = candidate;
      bestArea = area;
    }
  }
  return best;
}

function inlineSvgStyles(origSvg: SVGSVGElement, cloneSvg: SVGSVGElement): void {
  for (const fo of cloneSvg.querySelectorAll("foreignObject")) {
    fo.remove();
  }
  if (typeof window === "undefined" || !window.getComputedStyle) return;
  const origNodes = [origSvg, ...origSvg.querySelectorAll("*")];
  const cloneNodes = [cloneSvg, ...cloneSvg.querySelectorAll("*")];
  const count = Math.min(origNodes.length, cloneNodes.length);

  for (let i = 0; i < count; i++) {
    const orig = origNodes[i];
    const clone = cloneNodes[i];
    if (!(clone instanceof SVGElement || clone instanceof HTMLElement)) continue;
    const computed = window.getComputedStyle(orig);
    for (const prop of SVG_STYLE_PROPS) {
      const value = computed[prop];
      if (value) {
        clone.style[prop] = value;
      }
    }
  }
}

export function cloneSvgForExport(
  svg: SVGSVGElement,
  width: number,
  height: number
): SVGSVGElement {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("xmlns:xlink", "http://www.w3.org/1999/xlink");
  clone.setAttribute("width", String(width));
  clone.setAttribute("height", String(height));
  clone.style.width = `${width}px`;
  clone.style.height = `${height}px`;
  if (!clone.getAttribute("viewBox")) {
    clone.setAttribute("viewBox", `0 0 ${width} ${height}`);
  }
  inlineSvgStyles(svg, clone);
  return clone;
}

function loadSvgImage(svgMarkup: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const blob = new Blob([svgMarkup], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Could not render chart SVG to image."));
    };
    img.src = url;
  });
}

function drawLegend(
  ctx: CanvasRenderingContext2D,
  items: ChartLegendItem[],
  xStart: number,
  yStart: number,
  maxWidth: number,
  textColor: string
): number {
  if (items.length === 0) return 0;
  ctx.save();
  ctx.font = '500 11px Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
  ctx.textBaseline = "middle";
  let x = xStart;
  let y = yStart + 10;
  const rowHeight = 20;

  for (const item of items) {
    const itemWidth = 18 + ctx.measureText(item.label).width + 16;
    if (x > xStart && x + itemWidth > xStart + maxWidth) {
      x = xStart;
      y += rowHeight;
    }

    const color = item.color ?? "#6366f1";
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    if (item.marker === "line") {
      ctx.lineWidth = 2;
      ctx.setLineDash(item.dashed ? [4, 3] : []);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + 14, y);
      ctx.stroke();
      ctx.setLineDash([]);
    } else if (item.marker === "area") {
      ctx.fillStyle = item.fill ?? color;
      ctx.fillRect(x, y - 5, 14, 10);
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x, y - 5);
      ctx.lineTo(x + 14, y - 5);
      ctx.stroke();
    } else if (item.marker === "dot") {
      ctx.beginPath();
      ctx.arc(x + 6, y, 4, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.fillRect(x + 1, y - 5, 10, 10);
    }

    ctx.fillStyle = textColor;
    ctx.fillText(item.label, x + 18, y);
    x += itemWidth;
  }

  ctx.restore();
  return y - yStart + 14;
}

export interface ExportChartPngOptions {
  container: HTMLElement | null;
  cardElement?: HTMLElement | null;
  title: string;
  subtitle?: string;
  legend?: ChartLegendItem[];
  filename?: string;
}

export async function exportChartToPng({
  container,
  cardElement,
  title,
  subtitle,
  legend = [],
  filename,
}: ExportChartPngOptions): Promise<boolean> {
  const svg = findChartSvg(container);
  if (!svg) return false;

  const rect = svg.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width || Number(svg.getAttribute("width")) || 640));
  const height = Math.max(1, Math.round(rect.height || Number(svg.getAttribute("height")) || 260));

  const cloned = cloneSvgForExport(svg, width, height);
  const svgMarkup = new XMLSerializer().serializeToString(cloned);
  const img = await loadSvgImage(svgMarkup);

  const scheme = getResolvedColorScheme();
  const cardBg = cardElement && typeof window !== "undefined"
    ? window.getComputedStyle(cardElement).backgroundColor
    : undefined;
  const colors = getChartPngThemeColors(scheme, cardBg);

  const pad = 20;
  const headerHeight = subtitle ? 46 : 28;
  const contentWidth = Math.max(width, 320);
  const canvasWidth = contentWidth + pad * 2;

  const measureCanvas = document.createElement("canvas");
  const measureCtx = measureCanvas.getContext("2d");
  if (!measureCtx) return false;

  let legendHeight = 0;
  if (legend.length > 0) {
    measureCtx.font = '500 11px Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
    let x = pad;
    let rows = 1;
    for (const item of legend) {
      const w = 18 + measureCtx.measureText(item.label).width + 16;
      if (x > pad && x + w > pad + contentWidth) {
        x = pad;
        rows += 1;
      }
      x += w;
    }
    legendHeight = 10 + rows * 20 + 4;
  }

  const canvasHeight = pad + headerHeight + height + legendHeight + pad;
  const scale = 2;
  const canvas = document.createElement("canvas");
  canvas.width = canvasWidth * scale;
  canvas.height = canvasHeight * scale;

  const ctx = canvas.getContext("2d");
  if (!ctx) return false;

  ctx.scale(scale, scale);
  ctx.fillStyle = colors.background;
  ctx.fillRect(0, 0, canvasWidth, canvasHeight);

  ctx.fillStyle = colors.title;
  ctx.font = '600 14px Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
  ctx.textBaseline = "top";
  ctx.fillText(title, pad, pad);

  if (subtitle) {
    ctx.fillStyle = colors.subtitle;
    ctx.font = '400 11px Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
    ctx.fillText(subtitle, pad, pad + 20);
  }

  ctx.drawImage(img, pad, pad + headerHeight, width, height);

  if (legend.length > 0) {
    drawLegend(ctx, legend, pad, pad + headerHeight + height + 10, contentWidth, colors.legendText);
  }

  const pngBlob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!pngBlob) return false;

  downloadBlob(pngBlob, slugifyExportFilename(filename || title, "png"));
  return true;
}
