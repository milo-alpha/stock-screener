// CSV cell escaping for the screener export. EVERY field is quoted and
// embedded quotes are doubled (RFC 4180), so commas/newlines/quotes in
// any field — name, sector, reason strings, URLs — can never shift
// columns. String cells that a spreadsheet would read as a formula
// (leading =, +, -, @, tab or CR) get a leading apostrophe; numeric
// cells (including negatives) pass through untouched.
export function csvCell(v: string | number | null | undefined): string {
  if (v === null || v === undefined) return '""';
  if (typeof v === "number") return `"${String(v)}"`;
  const guarded = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
  return `"${guarded.replaceAll('"', '""')}"`;
}

export function csvRow(
  fields: readonly (string | number | null | undefined)[],
): string {
  return fields.map(csvCell).join(",");
}
