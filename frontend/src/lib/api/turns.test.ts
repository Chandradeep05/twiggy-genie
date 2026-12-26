import { describe, expect, it } from "vitest";
import { applySseEventToTurn, buildTurnsFromMessages } from "./turns";
import type { ConversationMessageResponse, DisplayTurn } from "./chat-types";

describe("turns helpers", () => {
  it("reconstructs persisted turns with tool_call and tool_result in chronological order", () => {
    const msgs: ConversationMessageResponse[] = [
      {
        id: "u1",
        turn_id: "t1",
        seq: 1,
        role: "user",
        content: "Find veg food",
        tool_name: null,
        tool_call_id: null,
        tool_payload: null,
        is_error: false,
        provider: null,
        model: null,
        created_at: "2026-12-26T00:00:00Z",
      },
      {
        id: "tc1",
        turn_id: "t1",
        seq: 2,
        role: "tool_call",
        content: null,
        tool_name: "search_restaurants",
        tool_call_id: "call_1",
        tool_payload: { city: "Delhi" },
        is_error: false,
        provider: null,
        model: null,
        created_at: "2026-12-26T00:00:01Z",
      },
      {
        id: "tr1",
        turn_id: "t1",
        seq: 3,
        role: "tool_result",
        content: null,
        tool_name: "search_restaurants",
        tool_call_id: "call_1",
        tool_payload: { code: "TOOL_NOT_ALLOWED", message: "Blocked." },
        is_error: true,
        provider: null,
        model: null,
        created_at: "2026-12-26T00:00:02Z",
      },
      {
        id: "a1",
        turn_id: "t1",
        seq: 4,
        role: "assistant",
        content: "Sorry, that action is blocked.",
        tool_name: null,
        tool_call_id: null,
        tool_payload: null,
        is_error: false,
        provider: "gemini",
        model: "gemini-helium",
        created_at: "2026-12-26T00:00:03Z",
      },
    ];

    const turns = buildTurnsFromMessages(msgs);
    expect(turns).toHaveLength(1);
    expect(turns[0].userContent).toBe("Find veg food");
    expect(turns[0].assistantContent).toBe("Sorry, that action is blocked.");
    expect(turns[0].tools).toHaveLength(1);
    expect(turns[0].tools[0]).toMatchObject({
      toolCallId: "call_1",
      toolName: "search_restaurants",
      status: "failed",
      errorCode: "TOOL_NOT_ALLOWED",
      errorMessage: "Blocked.",
    });
  });

  it("applies SSE events incrementally without duplicating tool entries or commerce badges", () => {
    let turn: DisplayTurn = {
      turnId: "temp",
      userContent: "hi",
      assistantContent: "",
      tools: [],
      commerceEvents: [],
      state: "streaming",
      createdAt: "2026-12-26T00:00:00Z",
    };

    turn = applySseEventToTurn(turn, {
      id: "t1:1",
      event: "message_started",
      data: { conversation_id: "c1", turn_id: "t1", user_message_id: "u1", seq: 1 },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:2",
      event: "tool_call_started",
      data: { tool_call_id: "tc1", tool_name: "add_to_cart", arguments_summary: { dish_id: "D1" } },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:3",
      event: "tool_call_started",
      data: { tool_call_id: "tc1", tool_name: "add_to_cart" },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:4",
      event: "tool_call_completed",
      data: { tool_call_id: "tc1", tool_name: "add_to_cart", summary: "Added." },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:5",
      event: "cart_updated",
      data: { version: 1 },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:6",
      event: "assistant_delta",
      data: { turn_id: "t1", delta: "Added " },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:7",
      event: "assistant_delta",
      data: { turn_id: "t1", delta: "to cart." },
    });
    turn = applySseEventToTurn(turn, {
      id: "t1:8",
      event: "message_completed",
      data: {
        turn_id: "t1",
        assistant_message_id: "a1",
        provider: "gemini",
        model: "m",
        state: "completed",
      },
    });

    expect(turn.turnId).toBe("t1");
    expect(turn.tools).toHaveLength(1);
    expect(turn.tools[0].status).toBe("completed");
    expect(turn.commerceEvents).toEqual(["cart_updated"]);
    expect(turn.assistantContent).toBe("Added to cart.");
    expect(turn.state).toBe("completed");
  });
});
