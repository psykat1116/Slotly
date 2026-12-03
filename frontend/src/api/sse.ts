/**
 * Minimal Server-Sent Events parser for streamed `fetch` responses.
 *
 * `EventSource` can't send POST bodies or custom headers (we need the CSRF
 * header), so the chat response is read with `fetch` and parsed here.
 * Network chunks can split an event anywhere, so text is buffered until a
 * blank line ends an event.
 */

export interface SSEEvent {
  event: string;
  data: unknown;
}

export class SSEParser {
  private buffer = "";

  /** Add a chunk of text; return the events it completed. */
  feed(chunk: string): SSEEvent[] {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    const blocks = this.buffer.split("\n\n");
    this.buffer = blocks.pop() ?? ""; // last piece may be incomplete
    return blocks.map(parseBlock).filter((e): e is SSEEvent => e !== null);
  }
}

function parseBlock(block: string): SSEEvent | null {
  let event = "message";

  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith(":")) continue; // comment / keep-alive

    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") dataLines.push(value);
  }

  if (dataLines.length === 0) return null;
  const raw = dataLines.join("\n");
  try {
    return {
      event,
      data: JSON.parse(raw),
    };
  } catch {
    return {
      event,
      data: raw,
    };
  }
}
