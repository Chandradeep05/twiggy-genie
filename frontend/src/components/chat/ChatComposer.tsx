"use client";

import React, { useRef } from "react";
import { ArrowUp, Square } from "lucide-react";
import { MAX_CHAT_CONTENT_LENGTH } from "@/lib/api/chat-types";
import { Button } from "@/components/ui/primitives";

export interface ChatComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop?: () => void;
  isStreaming: boolean;
  disabled?: boolean;
  placeholder?: string;
}

export function ChatComposer({
  value,
  onChange,
  onSubmit,
  onStop,
  isStreaming,
  disabled = false,
  placeholder = "Ask Genie to find dishes, check menus, or plan your meal…",
}: ChatComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const trimmed = value.trim();
  const canSend = !disabled && !isStreaming && trimmed.length > 0 && value.length <= MAX_CHAT_CONTENT_LENGTH;
  const nearLimit = value.length >= MAX_CHAT_CONTENT_LENGTH - 300;

  function handleKeyDown(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (canSend) onSubmit();
    }
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (canSend) onSubmit();
      }}
      className="border-t border-border bg-surface px-4 py-3 sm:px-6"
    >
      <div className="mx-auto max-w-3xl">
        <div className="flex items-end gap-2 rounded-[var(--radius-card)] border border-border bg-canvas px-3 py-2 focus-within:border-brand">
          <textarea
            ref={textareaRef}
            aria-label="Message Twiggy Genie"
            rows={1}
            maxLength={MAX_CHAT_CONTENT_LENGTH}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={disabled}
            placeholder={placeholder}
            className="max-h-40 min-h-[2.25rem] flex-1 resize-none bg-transparent py-1.5 text-sm leading-relaxed text-ink placeholder:text-ink-muted focus:outline-none disabled:opacity-60"
          />
          {isStreaming ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={onStop}
              aria-label="Stop generating"
              className="shrink-0"
            >
              <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              Stop
            </Button>
          ) : (
            <Button
              type="submit"
              size="sm"
              disabled={!canSend}
              aria-label="Send message"
              className="h-9 w-9 shrink-0 px-0"
            >
              <ArrowUp className="h-4 w-4" aria-hidden="true" />
            </Button>
          )}
        </div>
        <div className="mt-1.5 flex items-center justify-between text-[11px] text-ink-muted">
          <span>Enter to send · Shift+Enter for new line</span>
          {nearLimit && (
            <span className="tabular-nums">
              {value.length}/{MAX_CHAT_CONTENT_LENGTH}
            </span>
          )}
        </div>
      </div>
    </form>
  );
}
