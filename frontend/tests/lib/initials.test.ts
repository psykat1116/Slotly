import { describe, expect, it } from "vitest";
import { initialsFromEmail } from "../../src/lib/initials";

describe("initialsFromEmail", () => {
  it("takes the first letters of dotted or dashed names", () => {
    expect(initialsFromEmail("priya.sharma@example.com")).toBe("PS");
    expect(initialsFromEmail("rahul-k@example.com")).toBe("RK");
  });

  it("falls back to the first two letters, skipping digits", () => {
    expect(initialsFromEmail("ss272225@kgp.ac.in")).toBe("SS");
    expect(initialsFromEmail("12345@x.com")).toBe("?");
  });
});
