import type {
  ConversationMessageResponse,
  DisplayTurn,
  ParsedSseEvent,
  ToolActivityItem,
} from "./chat-types";

/**
 * Reconstruct chronological DisplayTurn[] from persisted backend messages.
 * Preserves tool_call and tool_result records without inventing missing results.
 */
export function buildTurnsFromMessages(messages: ConversationMessageResponse[]): DisplayTurn[] {
  const ordered = [...messages].sort((a, b) => a.seq - b.seq);
  const byTurn = new Map<string, DisplayTurn>();
  const turnOrder: string[] = [];

  const ensureTurn = (msg: ConversationMessageResponse): DisplayTurn => {
    let existing = byTurn.get(msg.turn_id);
    if (!existing) {
      existing = {
        turnId: msg.turn_id,
        assistantContent: "",
        tools: [],
        commerceEvents: [],
        state: "completed",
        createdAt: msg.created_at,
      };
      byTurn.set(msg.turn_id, existing);
      turnOrder.push(msg.turn_id);
    }
    return existing;
  };

  for (const msg of ordered) {
    const turn = ensureTurn(msg);
    if (msg.role === "user") {
      turn.userMessageId = msg.id;
      turn.userContent = msg.content ?? "";
    } else if (msg.role === "assistant") {
      turn.assistantMessageId = msg.id;
      turn.assistantContent = msg.content ?? "";
      turn.provider = msg.provider;
      turn.model = msg.model;
      turn.state = "completed";
    } else if (msg.role === "tool_call") {
      const callId = msg.tool_call_id ?? msg.id;
      if (!turn.tools.some((t) => t.toolCallId === callId)) {
        turn.tools.push({
          toolCallId: callId,
          toolName: msg.tool_name ?? "tool",
          status: "completed",
          argumentsSummary: msg.tool_payload ?? undefined,
        });
      }
    } else if (msg.role === "tool_result") {
      const callId = msg.tool_call_id ?? msg.id;
      const existing = turn.tools.find((t) => t.toolCallId === callId);
      const errCode =
        msg.is_error && msg.tool_payload && typeof msg.tool_payload.code === "string"
          ? msg.tool_payload.code
          : undefined;
      const errMessage =
        msg.is_error && msg.tool_payload && typeof msg.tool_payload.message === "string"
          ? msg.tool_payload.message
          : undefined;

      if (existing) {
        existing.status = msg.is_error ? "failed" : "completed";
        existing.resultData = msg.tool_payload ?? undefined;
        existing.errorCode = errCode;
        existing.errorMessage = errMessage;
      } else {
        turn.tools.push({
          toolCallId: callId,
          toolName: msg.tool_name ?? "tool",
          status: msg.is_error ? "failed" : "completed",
          resultData: msg.tool_payload ?? undefined,
          errorCode: errCode,
          errorMessage: errMessage,
        });
      }
    }
  }

  // Mark user-only turns (without an assistant reply) as interrupted rather than completed.
  return turnOrder.map((id) => {
    const turn = byTurn.get(id)!;
    if (!turn.assistantMessageId && turn.state === "completed") {
      turn.state = "interrupted";
    }
    return turn;
  });
}

/** Apply a single parsed SSE event immutably to a streaming DisplayTurn. */
export function applySseEventToTurn(turn: DisplayTurn, event: ParsedSseEvent): DisplayTurn {
  switch (event.event) {
    case "message_started":
      return {
        ...turn,
        turnId: event.data.turn_id,
        userMessageId: event.data.user_message_id,
        state: "streaming",
      };
    case "tool_call_started": {
      const exists = turn.tools.some((t) => t.toolCallId === event.data.tool_call_id);
      if (exists) return turn;
      const nextTool: ToolActivityItem = {
        toolCallId: event.data.tool_call_id,
        toolName: event.data.tool_name,
        status: "running",
        argumentsSummary: event.data.arguments_summary,
      };
      return { ...turn, tools: [...turn.tools, nextTool] };
    }
    case "tool_call_completed": {
      const tools = turn.tools.map((t) =>
        t.toolCallId === event.data.tool_call_id
          ? {
              ...t,
              status: "completed" as const,
              summary: event.data.summary,
              resultData: event.data.data,
            }
          : t
      );
      if (!tools.some((t) => t.toolCallId === event.data.tool_call_id)) {
        tools.push({
          toolCallId: event.data.tool_call_id,
          toolName: event.data.tool_name,
          status: "completed",
          summary: event.data.summary,
          resultData: event.data.data,
        });
      }
      return { ...turn, tools };
    }
    case "tool_call_failed": {
      const tools = turn.tools.map((t) =>
        t.toolCallId === event.data.tool_call_id
          ? {
              ...t,
              status: "failed" as const,
              errorCode: event.data.code,
              errorMessage: event.data.message,
            }
          : t
      );
      if (!tools.some((t) => t.toolCallId === event.data.tool_call_id)) {
        tools.push({
          toolCallId: event.data.tool_call_id,
          toolName: event.data.tool_name,
          status: "failed",
          errorCode: event.data.code,
          errorMessage: event.data.message,
        });
      }
      return { ...turn, tools };
    }
    case "cart_updated":
    case "order_preview_ready":
    case "confirmation_required":
      return turn.commerceEvents.includes(event.event)
        ? turn
        : { ...turn, commerceEvents: [...turn.commerceEvents, event.event] };
    case "assistant_delta":
      return {
        ...turn,
        turnId: event.data.turn_id || turn.turnId,
        assistantContent: turn.assistantContent + event.data.delta,
        state: "streaming",
      };
    case "message_completed":
      return {
        ...turn,
        turnId: event.data.turn_id,
        assistantMessageId: event.data.assistant_message_id,
        provider: event.data.provider,
        model: event.data.model,
        state: event.data.state === "replayed" ? "replayed" : "completed",
      };
    case "error":
      return {
        ...turn,
        state: event.data.code === "PROVIDER_STREAM_INTERRUPTED" ? "interrupted" : "error",
        errorCode: event.data.code,
        errorMessage: event.data.message,
        retryable: event.data.retryable,
      };
  }
}

export function generateClientTurnId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `turn-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}
