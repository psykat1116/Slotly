import { describe, expect, it } from "vitest";
import { toolLabel } from "../../../src/features/chat/toolLabels";

describe("toolLabel", () => {
  it("uses present tense while running and past tense when done", () => {
    expect(toolLabel("find_free_slots", "running")).toBe("Looking for free slots");
    expect(toolLabel("find_free_slots", "done")).toBe("Found free slots");
  });

  it("marks failed steps and handles unknown tools", () => {
    expect(toolLabel("create_event", "failed")).toBe("Booking the meeting (didn't work)");
    expect(toolLabel("mystery_tool")).toBe("Working on it");
    expect(toolLabel("mystery_tool", "done")).toBe("Finished a step");
  });
});
