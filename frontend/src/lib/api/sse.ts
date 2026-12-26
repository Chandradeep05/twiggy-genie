import { KNOWN_SSE_EVENTS, type ParsedSseEvent, type SseEventName } from "./chat-types";

export interface SseParseResult {
  events: ParsedSseEvent[];
  malformedCount: number;
  unknownCount: number;
}

/**
 * Incremental SSE frame parser supporting:
 * - Arbitrary chunk boundaries
 * - Multiple events per chunk
 * - Multiline `data:` fields
 * - CRLF (`\r\n`) and LF (`\n`) endings
 * - Comment / keepalive lines (`: ping`)
 * - Safe handling of malformed JSON & incomplete final chunks
 */
export class SseParser {
  private buffer = "";

  push(chunk: string): SseParseResult {
    // Normalize CRLF and standalone CR to LF for frame boundary parsing.
    this.buffer += chunk.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const result: SseParseResult = { events: [], malformedCount: 0, unknownCount: 0 };

    while (true) {
      const boundaryIndex = this.buffer.indexOf("\n\n");
      if (boundaryIndex === -1) break;

      const rawBlock = this.buffer.slice(0, boundaryIndex);
      this.buffer = this.buffer.slice(boundaryIndex + 2);
      this.parseBlock(rawBlock, result);
    }

    return result;
  }

  /** Discard or attempt final block parse on EOF (incomplete frames without \n\n are ignored). */
  flush(): SseParseResult {
    const result: SseParseResult = { events: [], malformedCount: 0, unknownCount: 0 };
    if (this.buffer.trim().length > 0) {
      // Only parse if the caller flushed a complete-looking event block; incomplete fragments are counted safely.
      const hadData = this.buffer.split("\n").some((line) => line.startsWith("data:"));
      if (hadData) {
        result.malformedCount += 1;
      }
    }
    this.buffer = "";
    return result;
  }

  private parseBlock(block: string, result: SseParseResult): void {
    const lines = block.split("\n");
    let id = "";
    let eventName = "";
    const dataLines: string[] = [];

    for (const line of lines) {
      if (!line || line.startsWith(":")) {
        // Empty line or SSE comment / keepalive ping.
        continue;
      }
      const colonIdx = line.indexOf(":");
      const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
      let value = colonIdx === -1 ? "" : line.slice(colonIdx + 1);
      if (value.startsWith(" ")) {
        value = value.slice(1);
      }

      if (field === "id") {
        id = value;
      } else if (field === "event") {
        eventName = value;
      } else if (field === "data") {
        dataLines.push(value);
      }
    }

    if (!eventName && dataLines.length === 0) {
      return;
    }

    if (!KNOWN_SSE_EVENTS.has(eventName)) {
      result.unknownCount += 1;
      return;
    }

    if (dataLines.length === 0) {
      result.malformedCount += 1;
      return;
    }

    const rawJson = dataLines.join("\n");
    try {
      const parsed = JSON.parse(rawJson) as Record<string, unknown>;
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        result.malformedCount += 1;
        return;
      }
      result.events.push({
        id,
        event: eventName as SseEventName,
        data: parsed,
      } as ParsedSseEvent);
    } catch {
      result.malformedCount += 1;
    }
  }
}

export async function consumeSseStream(
  body: ReadableStream<Uint8Array>,
  handlers: {
    onEvent: (event: ParsedSseEvent) => void;
    onMalformed?: () => void;
    signal?: AbortSignal;
  }
): Promise<{ malformedCount: number; unknownCount: number }> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  const parser = new SseParser();
  let malformedCount = 0;
  let unknownCount = 0;

  try {
    while (true) {
      if (handlers.signal?.aborted) {
        await reader.cancel().catch(() => {});
        break;
      }
      const { value, done } = await reader.read();
      if (done) {
        const trailing = decoder.decode();
        if (trailing) {
          const r = parser.push(trailing);
          malformedCount += r.malformedCount;
          unknownCount += r.unknownCount;
          if (r.malformedCount > 0) handlers.onMalformed?.();
          for (const ev of r.events) handlers.onEvent(ev);
        }
        const flushed = parser.flush();
        malformedCount += flushed.malformedCount;
        unknownCount += flushed.unknownCount;
        break;
      }

      const text = decoder.decode(value, { stream: true });
      const parsed = parser.push(text);
      malformedCount += parsed.malformedCount;
      unknownCount += parsed.unknownCount;
      if (parsed.malformedCount > 0) handlers.onMalformed?.();
      for (const ev of parsed.events) handlers.onEvent(ev);
    }
  } finally {
    reader.releaseLock();
  }

  return { malformedCount, unknownCount };
}
