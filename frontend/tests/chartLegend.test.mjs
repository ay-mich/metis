import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement, Fragment } from "react";
import { Area, Bar, Line, ReferenceLine, YAxis } from "recharts";
import { chartLegendItems } from "../src/lib/chartLegend.ts";

test("dual-axis legends use plotted axis orientation and series styles", () => {
  const chart = createElement(Fragment, null,
    createElement(YAxis, { yAxisId: "percentage", orientation: "right" }),
    createElement(YAxis, { yAxisId: "volume" }),
    createElement(Line, { name: "Error rate", stroke: "#ff3300", yAxisId: "percentage", strokeDasharray: "3 3" }),
    createElement(Bar, { name: "Requests", fill: "#4444dd", yAxisId: "volume" }),
    createElement(Area, { name: "Successful requests", stroke: "#156642", fill: "#d8f3e9", yAxisId: "volume" }),
  );
  assert.deepEqual(
    chartLegendItems(chart).map(({ label, color, marker, dashed, axis }) => [label, color, marker, dashed, axis]),
    [
      ["Error rate", "#ff3300", "line", true, "right"],
      ["Requests", "#4444dd", "bar", false, "left"],
      ["Successful requests", "#156642", "area", false, "left"],
    ],
  );
});

test("a single-axis chart identifies reference lines and point-only markers", () => {
  const chart = createElement(Fragment, null,
    createElement(YAxis),
    createElement(ReferenceLine, { y: 70, label: { value: "70% target" }, stroke: "#156642", strokeDasharray: "4 4" }),
    createElement(Line, { name: "Cache hit ratio", stroke: "#156642" }),
    createElement(Line, { name: "Cache drop anomaly", stroke: "transparent", dot: { fill: "#bb8800" } }),
    createElement(Line, { name: "Excluded", stroke: "#222222", legendType: "none" }),
  );
  assert.deepEqual(
    chartLegendItems(chart).map(({ label, color, marker, dashed, axis }) => [label, color, marker, dashed, axis]),
    [
      ["70% target", "#156642", "line", true, undefined],
      ["Cache hit ratio", "#156642", "line", false, undefined],
      ["Cache drop anomaly", "#bb8800", "dot", false, undefined],
    ],
  );
});
