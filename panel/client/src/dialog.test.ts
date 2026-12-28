import { describe, expect, test } from "bun:test";
import { trapTargetIndex } from "./dialog";

describe("trapTargetIndex (modal Tab trap)", () => {
  test("wraps at both edges", () => {
    expect(trapTargetIndex(3, 2, false)).toBe(0);
    expect(trapTargetIndex(3, 0, true)).toBe(2);
  });
  test("mid-list Tab is left to the browser", () => {
    expect(trapTargetIndex(3, 0, false)).toBeNull();
    expect(trapTargetIndex(3, 1, true)).toBeNull();
    expect(trapTargetIndex(3, 2, true)).toBeNull();
  });
  test("focus outside the dialog is pulled to an edge", () => {
    expect(trapTargetIndex(3, -1, false)).toBe(0);
    expect(trapTargetIndex(3, -1, true)).toBe(2);
  });
  test("no focusable items", () => {
    expect(trapTargetIndex(0, -1, false)).toBeNull();
  });
});
