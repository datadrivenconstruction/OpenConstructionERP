import { existsSync, readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

// The lien-waiver strings live in the feature's own overlay files, not the shared bundles.
const base = [
  resolve(process.cwd(), "src/features/subcontractors/locales"),
  resolve(process.cwd(), "frontend/src/features/subcontractors/locales"),
];
const dir = base.find(existsSync) as string;
const keysOf = (code: string) =>
  [
    ...readFileSync(resolve(dir, `${code}.ts`), "utf8").matchAll(
      /"(subcontractors\.lien_waiver\.[a-z_]+)":/g,
    ),
  ]
    .map((m) => m[1])
    .sort();

describe("lien waiver feature locales", () => {
  const codes = readdirSync(dir)
    .filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"))
    .map((f) => f.slice(0, -3));

  it("has a file for the shared languages", () => {
    expect(codes.length).toBeGreaterThanOrEqual(40);
    expect(codes).toContain("de");
    expect(codes).toContain("en");
  });

  it("carries the same keys in every language", () => {
    const en = keysOf("en");
    expect(en.length).toBe(19);
    for (const code of codes) expect(keysOf(code), code).toEqual(en);
  });
});
