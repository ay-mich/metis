export type CsvCell = string | number | boolean | null | undefined;

export interface CsvExportData {
  headers: string[];
  rows: CsvCell[][];
}

export interface CsvColumnDef<T> {
  label: string;
  sortValue?: (row: T) => string | number | null | undefined;
  searchValue?: (row: T) => string;
  exportValue?: (row: T) => CsvCell;
  exportable?: boolean;
}

export function resolveTableCsvData<T>(
  columns: CsvColumnDef<T>[],
  rows: T[],
  exportRows?: (rows: T[]) => CsvExportData
): CsvExportData {
  if (exportRows) {
    return exportRows(rows);
  }
  const exportCols = columns.filter(
    (col) => col.exportable !== false && Boolean(col.exportValue || col.sortValue || col.searchValue)
  );
  return {
    headers: exportCols.map((col) => col.label),
    rows: rows.map((row) =>
      exportCols.map((col) => {
        if (col.exportValue) return col.exportValue(row);
        if (col.sortValue) return col.sortValue(row);
        if (col.searchValue) return col.searchValue(row);
        return "";
      })
    ),
  };
}

export function normalizeCsvFilename(filename: string): string {
  const trimmed = filename.trim() || "export";
  return trimmed.toLowerCase().endsWith(".csv") ? trimmed : `${trimmed}.csv`;
}

export function buildCsvContent(
  headers: string[],
  rows: CsvCell[][]
): string {
  const escapeCell = (val: CsvCell): string => {
    if (val === null || val === undefined) return "";
    const formula = typeof val === "string" && (
      /^[\t\r\n]/.test(val) || /^[=+\-@＝＋－＠]/.test(val.trimStart())
    );
    const str = formula ? `'${val}` : String(val);
    if (str.includes(",") || str.includes('"') || str.includes("\n") || str.includes("\r")) {
      return `"${str.replaceAll('"', '""')}"`;
    }
    return str;
  };

  const lines = [
    headers.map(escapeCell).join(","),
    ...rows.map((row) => row.map(escapeCell).join(",")),
  ];
  return lines.join("\n") + "\n";
}

export function downloadCsv(
  filename: string,
  headers: string[],
  rows: CsvCell[][]
): void {
  downloadBlob(
    new Blob([buildCsvContent(headers, rows)], { type: "text/csv;charset=utf-8;" }),
    normalizeCsvFilename(filename)
  );
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
