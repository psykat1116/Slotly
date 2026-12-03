import { describe, expect, it } from "vitest";
import { resolveTheme } from "../../src/theme/useTheme";

describe("resolveTheme", () => {
  it("follows the system only when 'system' is chosen", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });
});
