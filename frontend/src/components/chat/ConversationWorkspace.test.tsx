import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ConversationWorkspace } from "./ConversationWorkspace";
import { ApiError } from "@/lib/api/errors";

const pushMock = vi.fn();
const replaceMock = vi.fn();
const signOutMock = vi.fn();

const listConversationsMock = vi.fn();
const createConversationMock = vi.fn();
const getConversationMock = vi.fn();
const deleteConversationMock = vi.fn();
const openConversationStreamMock = vi.fn();
const handleSseCartUpdatedMock = vi.fn();
const openPreviewMock = vi.fn();
const confirmOrderSpy = vi.fn();

const stableApiClient = {
  listConversations: listConversationsMock,
  createConversation: createConversationMock,
  getConversation: getConversationMock,
  deleteConversation: deleteConversationMock,
  openConversationStream: openConversationStreamMock,
};

let currentUser: { id: string; email: string } | null = { id: "u1", email: "u1@example.com" };

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: currentUser,
    session: currentUser ? { access_token: "jwt" } : null,
    isLoading: false,
    configError: null,
    apiClient: stableApiClient,
    signOut: signOutMock,
  }),
}));

vi.mock("@/contexts/CartContext", () => ({
  useCart: () => ({
    state: {
      ownerUserId: currentUser?.id ?? null,
      status: "confirmed",
      cart: null,
      loadError: null,
      mutationError: null,
      pendingTarget: null,
      lastUpdatedAt: null,
    },
    refreshCart: vi.fn(),
    handleSseCartUpdated: handleSseCartUpdatedMock,
    setItemQuantity: vi.fn(),
    removeItem: vi.fn(),
    clearCart: vi.fn(),
    dismissMutationError: vi.fn(),
  }),
}));

vi.mock("@/contexts/OrderPreviewContext", () => ({
  useOrderPreview: () => ({
    state: { isOpen: false, status: "closed", preview: null, error: null, deliverySummary: null, ackBudgetChecked: false, ackHighValueChecked: false, customerInstructions: "", ownerUserId: null },
    openPreview: openPreviewMock,
    closePreview: vi.fn(),
    setAckBudgetChecked: vi.fn(),
    setAckHighValueChecked: vi.fn(),
    setCustomerInstructions: vi.fn(),
    submitAcknowledgements: vi.fn(),
    confirmOrder: confirmOrderSpy,
  }),
}));

function sseResponse(raw: string): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(raw));
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

describe("ConversationWorkspace", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/");
    currentUser = { id: "u1", email: "u1@example.com" };
    listConversationsMock.mockResolvedValue({
      items: [],
      pagination: { page: 1, page_size: 30, total: 0, total_pages: 0 },
    });
  });

  it("renders empty state with starter prompts and fills composer on click", async () => {
    render(<ConversationWorkspace />);
    expect(await screen.findByText("What are you craving today?")).toBeInTheDocument();
    expect(screen.getAllByText(/Your cart is empty/i).length).toBeGreaterThan(0);

    const sendBtn = screen.getByRole("button", { name: "Send message" });
    expect(sendBtn).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /Find veg North Indian/i }));
    const textarea = screen.getByLabelText("Message Twiggy Genie") as HTMLTextAreaElement;
    expect(textarea.value).toContain("veg North Indian");
    expect(sendBtn).not.toBeDisabled();
  });

  it("creates conversation, streams tool activity and deltas, and supports Shift+Enter", async () => {
    createConversationMock.mockResolvedValue({
      id: "conv-1",
      title: "Find paneer",
      active_turn_id: null,
      created_at: "2026-12-26T00:00:00Z",
      updated_at: "2026-12-26T00:00:00Z",
    });
    openConversationStreamMock.mockResolvedValue(
      sseResponse(
        'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-1","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
          'id: t1:2\nevent: tool_call_started\ndata: {"tool_call_id":"tc1","tool_name":"search_restaurants","arguments_summary":{"city":"Delhi"}}\n\n' +
          'id: t1:3\nevent: tool_call_completed\ndata: {"tool_call_id":"tc1","tool_name":"search_restaurants","summary":"Found 2 places"}\n\n' +
          'id: t1:4\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Here are "}\n\n' +
          'id: t1:5\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"your options."}\n\n' +
          'id: t1:6\nevent: message_completed\ndata: {"turn_id":"t1","assistant_message_id":"a1","provider":"gemini","model":"m","state":"completed"}\n\n'
      )
    );

    render(<ConversationWorkspace />);
    const textarea = await screen.findByLabelText("Message Twiggy Genie");

    // Shift+Enter does not submit
    fireEvent.change(textarea, { target: { value: "Find paneer" } });
    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: true });
    expect(createConversationMock).not.toHaveBeenCalled();

    // Enter submits
    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: false });
    expect(await screen.findByText("Here are your options.")).toBeInTheDocument();
    expect(screen.getByText("1 step completed")).toBeInTheDocument();
    expect(replaceMock).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe("/c/conv-1");

    fireEvent.click(screen.getByRole("button", { name: /1 step completed/i }));
    expect(screen.getByText("Searched restaurants")).toBeInTheDocument();
    expect(screen.getByText("Found 2 places")).toBeInTheDocument();
  });

  it("resets partial output and preserves client_turn_id on interrupted stream retry", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-2",
        title: "Retry test",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });
    openConversationStreamMock
      .mockResolvedValueOnce(
        sseResponse(
          'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-2","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
            'id: t1:2\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Partial response"}\n\n' +
            'id: t1:3\nevent: error\ndata: {"code":"PROVIDER_STREAM_INTERRUPTED","message":"Stream dropped.","retryable":true}\n\n'
        )
      )
      .mockResolvedValueOnce(
        sseResponse(
          'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-2","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
            'id: t1:2\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Complete response"}\n\n' +
            'id: t1:3\nevent: message_completed\ndata: {"turn_id":"t1","assistant_message_id":"a1","provider":"gemini","model":"m","state":"completed"}\n\n'
        )
      );

    render(<ConversationWorkspace initialConversationId="conv-2" />);
    const textarea = await screen.findByLabelText("Message Twiggy Genie");
    fireEvent.change(textarea, { target: { value: "Hello Genie" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("Partial response")).toBeInTheDocument();
    expect(await screen.findByText("Stream dropped.")).toBeInTheDocument();
    const firstTurnId = openConversationStreamMock.mock.calls[0][1].client_turn_id;

    fireEvent.click(screen.getByRole("button", { name: /Retry turn/i }));
    await waitFor(() => {
      expect(openConversationStreamMock).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByText("Complete response")).toBeInTheDocument();
    expect(screen.queryByText(/Partial response/)).not.toBeInTheDocument();
    const secondTurnId = openConversationStreamMock.mock.calls[1][1].client_turn_id;
    expect(secondTurnId).toBe(firstTurnId);
  });

  it("preserves draft content on pre-stream CONVERSATION_BUSY error", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-3",
        title: "Busy test",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });
    openConversationStreamMock.mockRejectedValue(
      new ApiError({ status: 409, code: "CONVERSATION_BUSY", message: "Busy." })
    );

    render(<ConversationWorkspace initialConversationId="conv-3" />);
    const textarea = (await screen.findByLabelText("Message Twiggy Genie")) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "Keep my text" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText(/still finishing the previous turn/i)).toBeInTheDocument();
    expect(textarea.value).toBe("Keep my text");
  });

  it("deletes conversation via inline confirmation and clears state on account switch", async () => {
    listConversationsMock.mockResolvedValue({
      items: [
        {
          id: "conv-del",
          title: "Old Dinner",
          active_turn_id: null,
          created_at: "2026-12-26T00:00:00Z",
          updated_at: "2026-12-26T00:00:00Z",
        },
      ],
      pagination: { page: 1, page_size: 30, total: 1, total_pages: 1 },
    });
    deleteConversationMock.mockResolvedValue(undefined);

    const { rerender } = render(<ConversationWorkspace />);
    expect(await screen.findByText("Old Dinner")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Delete Old Dinner" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete Old Dinner" }));
    await waitFor(() => {
      expect(deleteConversationMock).toHaveBeenCalledWith("conv-del");
    });
    expect(screen.queryByText("Old Dinner")).not.toBeInTheDocument();

    // Account switch clears previous state cleanly
    listConversationsMock.mockResolvedValue({
      items: [],
      pagination: { page: 1, page_size: 30, total: 0, total_pages: 0 },
    });
    currentUser = { id: "u2", email: "u2@example.com" };
    rerender(<ConversationWorkspace />);
    expect(await screen.findByText("u2@example.com")).toBeInTheDocument();
  });

  it("handles IDEMPOTENCY_CONFLICT distinctly while preserving draft", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-idem",
        title: "Idem test",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });
    openConversationStreamMock.mockRejectedValue(
      new ApiError({ status: 409, code: "IDEMPOTENCY_CONFLICT", message: "Conflict." })
    );

    render(<ConversationWorkspace initialConversationId="conv-idem" />);
    const textarea = (await screen.findByLabelText("Message Twiggy Genie")) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "Different content" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(
      await screen.findByText(/turn identifier was already used for different message content/i)
    ).toBeInTheDocument();
    expect(textarea.value).toBe("Different content");
  });

  it("renders tool_call_failed state accurately in ToolActivityStrip", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-tool-fail",
        title: "Tool fail",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });
    openConversationStreamMock.mockResolvedValue(
      sseResponse(
        'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-tool-fail","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
          'id: t1:2\nevent: tool_call_started\ndata: {"tool_call_id":"tc1","tool_name":"add_to_cart"}\n\n' +
          'id: t1:3\nevent: tool_call_failed\ndata: {"tool_call_id":"tc1","tool_name":"add_to_cart","code":"DIETARY_CONFLICT","message":"Dish violates veg diet."}\n\n' +
          'id: t1:4\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Could not add that item."}\n\n' +
          'id: t1:5\nevent: message_completed\ndata: {"turn_id":"t1","assistant_message_id":"a1","provider":"gemini","model":"m","state":"completed"}\n\n'
      )
    );

    render(<ConversationWorkspace initialConversationId="conv-tool-fail" />);
    const textarea = await screen.findByLabelText("Message Twiggy Genie");
    fireEvent.change(textarea, { target: { value: "Add item" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("1 step (1 failed)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /1 step \(1 failed\)/i }));
    expect(screen.getByText("Could not update cart")).toBeInTheDocument();
    expect(screen.getByText("Dish violates veg diet.")).toBeInTheDocument();
  });

  it("aborts active stream on Stop click and prevents leak on account switch", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-stop",
        title: "Stop test",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });

    let capturedSignal: AbortSignal | undefined;
    openConversationStreamMock.mockImplementation((_cid, _body, signal: AbortSignal) => {
      capturedSignal = signal;
      return new Promise<Response>((_resolve, reject) => {
        signal.addEventListener("abort", () => {
          reject(new ApiError({ status: 0, code: "REQUEST_ABORTED", message: "Stream cancelled." }));
        });
      });
    });

    const { rerender } = render(<ConversationWorkspace initialConversationId="conv-stop" />);
    const textarea = await screen.findByLabelText("Message Twiggy Genie");
    fireEvent.change(textarea, { target: { value: "Stream forever" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    const stopBtn = await screen.findByRole("button", { name: "Stop generating" });
    fireEvent.click(stopBtn);
    expect(capturedSignal?.aborted).toBe(true);
    expect(await screen.findByText("Response stopped.")).toBeInTheDocument();

    // Start a second stream and switch account while it is active
    fireEvent.change(textarea, { target: { value: "Old account secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByRole("button", { name: "Stop generating" });
    const secondSignal = capturedSignal;

    currentUser = { id: "u2", email: "u2@example.com" };
    rerender(<ConversationWorkspace />);
    expect(secondSignal?.aborted).toBe(true);
    expect(await screen.findByText("u2@example.com")).toBeInTheDocument();
    expect(screen.queryByText("Old account secret")).not.toBeInTheDocument();
  });

  it("triggers CartContext reconciliation on SSE cart_updated events (including view_cart)", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-cart-sse",
        title: "Cart SSE",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });
    openConversationStreamMock.mockResolvedValue(
      sseResponse(
        'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-cart-sse","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
          'id: t1:2\nevent: tool_call_completed\ndata: {"tool_call_id":"tc1","tool_name":"view_cart","summary":"Viewed cart"}\n\n' +
          'id: t1:3\nevent: cart_updated\ndata: {"version":1}\n\n' +
          'id: t1:4\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Checked your cart."}\n\n' +
          'id: t1:5\nevent: message_completed\ndata: {"turn_id":"t1","assistant_message_id":"a1","provider":"gemini","model":"m","state":"completed"}\n\n'
      )
    );

    render(<ConversationWorkspace initialConversationId="conv-cart-sse" />);
    const textarea = await screen.findByLabelText("Message Twiggy Genie");
    fireEvent.change(textarea, { target: { value: "Show cart" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("Checked your cart.")).toBeInTheDocument();
    expect(handleSseCartUpdatedMock).toHaveBeenCalledTimes(1);
  });

  it("surfaces Review & Confirm button on SSE order_preview_ready without auto-confirming", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-preview-sse",
        title: "Preview SSE",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 1, items: [] },
    });
    openConversationStreamMock.mockResolvedValue(
      sseResponse(
        'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-preview-sse","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
          'id: t1:2\nevent: order_preview_ready\ndata: {"preview_session_id":"11111111-1111-4111-8111-111111111111"}\n\n' +
          'id: t1:3\nevent: confirmation_required\ndata: {"preview_session_id":"11111111-1111-4111-8111-111111111111","required_acknowledgements":["BUDGET_EXCEEDED"],"total_paise":43000}\n\n' +
          'id: t1:4\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Your preview is ready."}\n\n' +
          'id: t1:5\nevent: message_completed\ndata: {"turn_id":"t1","assistant_message_id":"a1","provider":"gemini","model":"m","state":"completed"}\n\n'
      )
    );

    render(<ConversationWorkspace initialConversationId="conv-preview-sse" />);
    const textarea = await screen.findByLabelText("Message Twiggy Genie");
    fireEvent.change(textarea, { target: { value: "Preview my order" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("Your preview is ready.")).toBeInTheDocument();
    expect(confirmOrderSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Review & Confirm Order" }));
    expect(openPreviewMock).toHaveBeenCalledTimes(1);
    expect(confirmOrderSpy).not.toHaveBeenCalled();
  });

  it("removes aria-live from main and announces discrete turn status without streaming chatter (HF-04)", async () => {
    getConversationMock.mockResolvedValue({
      conversation: {
        id: "conv-a11y",
        title: "A11y",
        active_turn_id: null,
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
      messages: [],
      cart: { version: 0, items: [] },
    });
    openConversationStreamMock.mockResolvedValue(
      sseResponse(
        'id: t1:1\nevent: message_started\ndata: {"conversation_id":"conv-a11y","turn_id":"t1","user_message_id":"u1","seq":1}\n\n' +
          'id: t1:2\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Chunk 1 "}\n\n' +
          'id: t1:3\nevent: assistant_delta\ndata: {"turn_id":"t1","delta":"Chunk 2"}\n\n' +
          'id: t1:4\nevent: message_completed\ndata: {"turn_id":"t1","assistant_message_id":"a1","provider":"gemini","model":"m","state":"completed"}\n\n'
      )
    );

    render(<ConversationWorkspace initialConversationId="conv-a11y" />);
    const main = await screen.findByRole("main");
    expect(main).not.toHaveAttribute("aria-live");

    const textarea = await screen.findByLabelText("Message Twiggy Genie");
    fireEvent.change(textarea, { target: { value: "Hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("Chunk 1 Chunk 2")).toBeInTheDocument();
    const announcer = screen.getByRole("status");
    expect(announcer).toHaveAttribute("aria-live", "polite");
    expect(announcer.textContent).toBe("Genie response completed.");
    expect(announcer.textContent).not.toContain("Chunk 1");
  });

  it("applies dialog semantics, focus trap, and Escape focus restoration on mobile nav drawer (HF-03)", async () => {
    render(<ConversationWorkspace />);
    const openMenu = await screen.findByRole("button", { name: "Open conversations menu" });
    openMenu.focus();
    fireEvent.click(openMenu);

    const dialog = screen.getByRole("dialog", { name: "Conversations navigation" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.contains(document.activeElement)).toBe(true);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Conversations navigation" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(openMenu);
  });
});
