import { describe, expect, it } from "vitest";
import { SSEParser } from "../../src/api/sse";

describe("SSEParser", () => {
  it("parses complete events with JSON data", () => {
    const p = new SSEParser();
    expect(p.feed('event: reply\ndata: {"text":"hi"}\n\n')).toEqual([
      { event: "reply", data: { text: "hi" } },
    ]);
  });

  it("buffers events split across network chunks", () => {
    const p = new SSEParser();
    expect(p.feed('event: tool_start\ndata: {"na')).toEqual([]);
    expect(p.feed('me":"find_free_slots"}\n')).toEqual([]);
    expect(p.feed('\nevent: reply\ndata: {"text":"ok"}\n\n')).toEqual([
      { event: "tool_start", data: { name: "find_free_slots" } },
      { event: "reply", data: { text: "ok" } },
    ]);
  });

  it("handles several events in one chunk and CRLF line endings", () => {
    const p = new SSEParser();
    const events = p.feed(
      "event: a\r\ndata: 1\r\n\r\nevent: b\r\ndata: 2\r\n\r\n",
    );
    expect(events).toEqual([
      { event: "a", data: 1 },
      { event: "b", data: 2 },
    ]);
  });

  it("ignores comments and blocks without data", () => {
    const p = new SSEParser();
    expect(p.feed(": keep-alive\n\nevent: x\n\n")).toEqual([]);
  });

  it("defaults the event name and keeps non-JSON data as text", () => {
    const p = new SSEParser();
    expect(p.feed("data: hello\ndata: world\n\n")).toEqual([
      { event: "message", data: "hello\nworld" },
    ]);
  });
});
