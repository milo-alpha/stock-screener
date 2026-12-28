import { describe, expect, test } from "bun:test";
import { csvCell, csvRow } from "./csv";

describe("csvCell", () => {
  test("quotes every field and doubles embedded quotes", () => {
    expect(csvCell("plain")).toBe('"plain"');
    expect(csvCell('a"b')).toBe('"a""b"');
    expect(csvCell(42)).toBe('"42"');
    expect(csvCell(-1.5)).toBe('"-1.5"');
    expect(csvCell("")).toBe('""');
    expect(csvCell(null)).toBe('""');
    expect(csvCell(undefined)).toBe('""');
  });
  test("commas and newlines cannot shift columns", () => {
    expect(csvRow(["ACME, Inc.", "line1\nline2", "x"])).toBe(
      '"ACME, Inc.","line1\nline2","x"',
    );
  });
  test("formula-leading strings are guarded, numbers are not", () => {
    expect(csvCell("=SUM(A1:A2)")).toBe('"\'=SUM(A1:A2)"');
    expect(csvCell("+cmd")).toBe('"\'+cmd"');
    expect(csvCell("-cmd")).toBe('"\'-cmd"');
    expect(csvCell("@cmd")).toBe('"\'@cmd"');
    expect(csvCell(-2)).toBe('"-2"');
  });
});
