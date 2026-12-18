import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildCsvContent,
  downloadCsv,
  normalizeCsvFilename,
  resolveTableCsvData,
} from "../src/lib/csv.ts";
import {
  cloneSvgForExport,
  findChartSvg,
  getChartPngThemeColors,
  slugifyExportFilename,
} from "../src/lib/chartExport.ts";
import { getTooltip } from "../src/lib/tooltips.ts";

test("buildCsvContent neutralizes formula prefixes and escapes delimiters", () => {
  const csv = buildCsvContent(
    ["Team", "Notes", "Cost"],
    [
      ["=cmd()", 'hello, "world"', 12.5],
      ["+SUM(A1:A2)", "line1\nline2", null],
      ["-1+1", "@evil", undefined],
      ["\tleading-tab", "＝fullwidth", true],
    ]
  );

  assert.equal(
    csv,
    [
      "Team,Notes,Cost",
      "'=cmd(),\"hello, \"\"world\"\"\",12.5",
      "'+SUM(A1:A2),\"line1\nline2\",",
      "'-1+1,'@evil,",
      "'\tleading-tab,'＝fullwidth,true",
      "",
    ].join("\n")
  );
});

test("normalizeCsvFilename appends .csv only when missing", () => {
  assert.equal(normalizeCsvFilename("metis-spend"), "metis-spend.csv");
  assert.equal(normalizeCsvFilename("metis-spend.csv"), "metis-spend.csv");
  assert.equal(normalizeCsvFilename("metis-spend.CSV"), "metis-spend.CSV");
  assert.equal(normalizeCsvFilename("   "), "export.csv");
});

test("downloadCsv triggers formula-safe blob download and revokes object URL", async () => {
  const createdBlobs = [];
  const revokedUrls = [];
  let clicked = false;
  const anchor = {
    href: "",
    download: "",
    click() {
      clicked = true;
    },
  };

  const prevDoc = globalThis.document;
  const prevCreate = URL.createObjectURL;
  const prevRevoke = URL.revokeObjectURL;

  globalThis.document = {
    createElement: (tag) => (tag === "a" ? anchor : {}),
  };
  URL.createObjectURL = (blob) => {
    createdBlobs.push(blob);
    return "blob:metis-test-1";
  };
  URL.revokeObjectURL = (url) => {
    revokedUrls.push(url);
  };

  try {
    downloadCsv("spend-by-team", ["Team", "Spend"], [["=Core", 42]]);
    assert.equal(clicked, true);
    assert.equal(anchor.download, "spend-by-team.csv");
    assert.equal(anchor.href, "blob:metis-test-1");
    assert.deepEqual(revokedUrls, ["blob:metis-test-1"]);
    assert.equal(createdBlobs.length, 1);
    assert.equal(await createdBlobs[0].text(), "Team,Spend\n'=Core,42\n");
  } finally {
    globalThis.document = prevDoc;
    URL.createObjectURL = prevCreate;
    URL.revokeObjectURL = prevRevoke;
  }
});

test("resolveTableCsvData uses exportValue, falls back to sortValue/searchValue, and respects exportable=false", () => {
  const rows = [
    { name: "Alice", requests: 120, cost: 4.5, internal: "secret" },
    { name: "Bob", requests: 40, cost: null, internal: "hidden" },
  ];
  const columns = [
    { label: "Developer", sortValue: (r) => r.name, exportValue: (r) => `${r.name} (dev)` },
    { label: "Requests", sortValue: (r) => r.requests },
    { label: "Cost", searchValue: (r) => (r.cost === null ? "—" : `$${r.cost}`) },
    { label: "Action", sortValue: (r) => r.internal, exportable: false },
    { label: "IconOnly" },
  ];

  assert.deepEqual(resolveTableCsvData(columns, rows), {
    headers: ["Developer", "Requests", "Cost"],
    rows: [
      ["Alice (dev)", 120, "$4.5"],
      ["Bob (dev)", 40, "—"],
    ],
  });

  assert.deepEqual(
    resolveTableCsvData(columns, rows, (items) => ({
      headers: ["Name", "Count"],
      rows: items.map((r) => [r.name, r.requests]),
    })),
    {
      headers: ["Name", "Count"],
      rows: [
        ["Alice", 120],
        ["Bob", 40],
      ],
    }
  );
});

test("slugifyExportFilename produces clean filenames for PNG and CSV exports", () => {
  assert.equal(slugifyExportFilename("Daily Cache Hit Ratio (%) vs. 70% Target", "png"), "daily-cache-hit-ratio-vs-70-target.png");
  assert.equal(slugifyExportFilename("Known Daily Spend.png", "png"), "known-daily-spend.png");
  assert.equal(slugifyExportFilename("!!!", "csv"), "chart.csv");
});

test("getChartPngThemeColors respects active light and dark theme styling", () => {
  assert.deepEqual(getChartPngThemeColors("light"), {
    background: "#ffffff",
    title: "#0f172a",
    subtitle: "#64748b",
    legendText: "#475569",
  });
  assert.deepEqual(getChartPngThemeColors("dark"), {
    background: "#121a29",
    title: "#f8fafc",
    subtitle: "#94a3b8",
    legendText: "#cbd5e1",
  });
  assert.equal(getChartPngThemeColors("dark", "transparent").background, "#121a29");
  assert.equal(getChartPngThemeColors("dark", "rgb(18, 26, 41)").background, "rgb(18, 26, 41)");
});

test("findChartSvg prefers Recharts surface and falls back to largest non-icon SVG", () => {
  const smallIcon = { getBoundingClientRect: () => ({ width: 14, height: 14 }) };
  const largeSvg = { getBoundingClientRect: () => ({ width: 520, height: 260 }) };
  const rechartsSvg = { getBoundingClientRect: () => ({ width: 400, height: 200 }) };

  assert.equal(findChartSvg(null), null);
  assert.equal(
    findChartSvg({
      querySelector: (sel) => (sel === "svg.recharts-surface" ? rechartsSvg : null),
      querySelectorAll: () => [smallIcon, largeSvg],
    }),
    rechartsSvg
  );
  assert.equal(
    findChartSvg({
      querySelector: () => null,
      querySelectorAll: () => [smallIcon, largeSvg],
    }),
    largeSvg
  );
  assert.equal(
    findChartSvg({
      querySelector: () => null,
      querySelectorAll: () => [smallIcon],
    }),
    null
  );
});

test("cloneSvgForExport sets explicit XML namespace, dimensions, viewBox, and strips foreignObject", () => {
  const attrs = new Map();
  let removedForeignObject = false;
  const clone = {
    style: {},
    setAttribute: (k, v) => attrs.set(k, v),
    getAttribute: (k) => attrs.get(k) ?? null,
    querySelectorAll: (sel) =>
      sel === "foreignObject" ? [{ remove: () => { removedForeignObject = true; } }] : [],
  };
  const svg = {
    cloneNode: () => clone,
  };

  const result = cloneSvgForExport(svg, 640, 260);
  assert.equal(result, clone);
  assert.equal(attrs.get("xmlns"), "http://www.w3.org/2000/svg");
  assert.equal(attrs.get("width"), "640");
  assert.equal(attrs.get("height"), "260");
  assert.equal(attrs.get("viewBox"), "0 0 640 260");
  assert.equal(clone.style.width, "640px");
  assert.equal(clone.style.height, "260px");
  assert.equal(removedForeignObject, true);
});

test("export tooltips are registered in tooltips.ts", () => {
  const tableTip = getTooltip("table_export_csv");
  const chartTip = getTooltip("chart_export");
  assert.ok(tableTip.title && tableTip.text);
  assert.ok(chartTip.title && chartTip.text);
});
