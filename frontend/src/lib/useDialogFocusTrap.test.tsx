import React, { useRef, useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useDialogFocusTrap } from "./useDialogFocusTrap";

function TrapHarness({ canClose = true }: { canClose?: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement | null>(null);
  useDialogFocusTrap(open, ref, () => setOpen(false), canClose);

  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        Open Dialog
      </button>
      <button type="button">Outside Button</button>
      {open && (
        <div role="dialog" aria-modal="true" aria-label="Sample Dialog">
          <div ref={ref} tabIndex={-1}>
            <button type="button">First</button>
            <button type="button">Second</button>
            <button type="button" onClick={() => setOpen(false)}>
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

describe("useDialogFocusTrap", () => {
  it("moves initial focus inside, wraps Tab and Shift+Tab, and restores focus on Escape", () => {
    render(<TrapHarness />);
    const trigger = screen.getByRole("button", { name: "Open Dialog" });
    trigger.focus();
    expect(document.activeElement).toBe(trigger);

    fireEvent.click(trigger);
    const first = screen.getByRole("button", { name: "First" });
    const close = screen.getByRole("button", { name: "Close" });
    expect(document.activeElement).toBe(first);

    // Shift+Tab from first wraps to last
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(close);

    // Tab from last wraps back to first
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(first);

    // Escape closes and restores focus to trigger
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it("blocks Escape when canClose is false", () => {
    render(<TrapHarness canClose={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Open Dialog" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("handles dialogs with no focusable controls without throwing", () => {
    const onClose = vi.fn();
    function EmptyDialog() {
      const ref = useRef<HTMLDivElement | null>(null);
      useDialogFocusTrap(true, ref, onClose);
      return (
        <div role="dialog" aria-modal="true">
          <div ref={ref} tabIndex={-1}>
            Content only
          </div>
        </div>
      );
    }
    render(<EmptyDialog />);
    fireEvent.keyDown(document, { key: "Tab" });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
