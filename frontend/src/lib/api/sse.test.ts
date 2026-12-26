import { describe, expect, it } from "vitest";
import { SseParser, consumeSseStream } from "./sse";

describe("SseParser", () => {
  it("parses a single SSE event", () => {
    const parser = new SseParser();
    const res = parser.push(
      'id: t1:1\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Hello"}\n\n'
    );
    expect(res.malformedCount).toBe(0);
    expect(res.events).toEqual([
      { id: "t1:1", event: "assistant_delta", data: { turn_id: "t1", delta: "Hello" } },
    ]);
  });

  it("parses multiple events in a single chunk", () => {
    const parser = new SseParser();
    const chunk =
      'id: t1:1\nevent: message_started\ndata: {"conversation_id":"c1","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
      'id: t1:2\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Hi!"}\n\n';
    const res = parser.push(chunk);
    expect(res.events.map((e) => e.event)).toEqual(["message_started", "assistant_delta"]);
    expect(res.malformedCount).toBe(0);
  });

  it("reassembles events split across arbitrary chunk boundaries", () => {
    const parser = new SseParser();
    const r1 = parser.push('id: t1:1\nevent: assist');
    const r2 = parser.push('ant_delta\ndata: {"turn_id":"t1","del');
    const r3 = parser.push('ta":"world"}\n\n');
    expect(r1.events).toHaveLength(0);
    expect(r2.events).toHaveLength(0);
    expect(r3.events).toEqual([
      { id: "t1:1", event: "assistant_delta", data: { turn_id: "t1", delta: "world" } },
    ]);
  });

  it("handles multiline data fields and CRLF line endings", () => {
    const parser = new SseParser();
    const res = parser.push(
      'id: t1:1\r\nevent: assistant_delta\r\ndata: {"turn_id":"t1",\r\ndata: "delta":"line"}\r\n\r\n'
    );
    expect(res.malformedCount).toBe(0);
    expect(res.events).toEqual([
      { id: "t1:1", event: "assistant_delta", data: { turn_id: "t1", delta: "line" } },
    ]);
  });

  it("ignores ping comments and skips unknown events", () => {
    const parser = new SseParser();
    const res = parser.push(
      ': ping\n\nevent: status\ndata: {"stage":"thinking"}\n\nevent: error\ndata: {"code":"CONVERSATION_BUSY","message":"busy","retryable":true}\n\n'
    );
    expect(res.unknownCount).toBe(1);
    expect(res.malformedCount).toBe(0);
    expect(res.events).toEqual([
      {
        id: "",
        event: "error",
        data: { code: "CONVERSATION_BUSY", message: "busy", retryable: true },
      },
    ]);
  });

  it("counts malformed JSON and incomplete final chunks safely without throwing", () => {
    const parser = new SseParser();
    const r1 = parser.push('event: assistant_delta\ndata: {not-json}\n\n');
    expect(r1.malformedCount).toBe(1);
    expect(r1.events).toHaveLength(0);

    parser.push('event: assistant_delta\ndata: {"turn_id":"t1"');
    const flushed = parser.flush();
    expect(flushed.malformedCount).toBe(1);
  });

  it("continues parsing a valid event immediately after a malformed JSON frame", () => {
    const parser = new SseParser();
    const res = parser.push(
      'event: assistant_delta\ndata: {broken\n\n' +
        'id: t1:2\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Recovered"}\n\n'
    );
    expect(res.malformedCount).toBe(1);
    expect(res.events).toEqual([
      { id: "t1:2", event: "assistant_delta", data: { turn_id: "t1", delta: "Recovered" } },
    ]);
  });

  it("consumes ReadableStream chunks with UTF-8 decoding", async () => {
    const encoder = new TextEncoder();
    const payload = encoder.encode(
      'id: t1:1\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"₹250"}\n\n'
    );
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(payload.slice(0, 18));
        controller.enqueue(payload.slice(18));
        controller.close();
      },
    });
    const received: string[] = [];
    const summary = await consumeSseStream(stream, {
      onEvent: (ev) => {
        if (ev.event === "assistant_delta") received.push(ev.data.delta);
      },
    });
    expect(summary.malformedCount).toBe(0);
    expect(received).toEqual(["₹250"]);
  });
});
