"use client";

import React, { useState } from "react";
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { getToolDisplayLabel, type ToolActivityItem } from "@/lib/api/chat-types";

function sanitizeValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value, null, 2).slice(0, 600);
  } catch {
    return "";
  }
}

export function ToolActivityStrip({ tools }: { tools: ToolActivityItem[] }) {
  const [expanded, setExpanded] = useState(false);

  if (tools.length === 0) return null;

  const runningTool = tools.find((t) => t.status === "running");
  const failedCount = tools.filter((t) => t.status === "failed").length;
  const headerLabel = runningTool
    ? `${getToolDisplayLabel(runningTool.toolName, "running")}…`
    : failedCount > 0
      ? `${tools.length} step${tools.length === 1 ? "" : "s"} (${failedCount} failed)`
      : `${tools.length} step${tools.length === 1 ? "" : "s"} completed`;

  return (
    <div className="mb-2.5 rounded-[var(--radius-control)] border border-border bg-surface-muted/70 text-xs">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-ink-secondary transition-colors hover:text-ink"
      >
        <span className="flex items-center gap-2 font-medium">
          {runningTool ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-brand" aria-hidden="true" />
          ) : failedCount > 0 ? (
            <AlertCircle className="h-3.5 w-3.5 text-warning" aria-hidden="true" />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5 text-success" aria-hidden="true" />
          )}
          <span>{headerLabel}</span>
        </span>
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        )}
      </button>

      {expanded && (
        <ul className="space-y-1.5 border-t border-border px-3 py-2">
          {tools.map((tool) => {
            const detailText =
              tool.status === "failed"
                ? tool.errorMessage || tool.errorCode
                : tool.summary || undefined;
            const argsPreview =
              tool.argumentsSummary && Object.keys(tool.argumentsSummary).length > 0
                ? sanitizeValue(tool.argumentsSummary)
                : "";
            return (
              <li key={tool.toolCallId} className="space-y-0.5 text-ink-secondary">
                <div className="flex items-center gap-1.5">
                  {tool.status === "running" ? (
                    <Loader2 className="h-3 w-3 animate-spin text-brand" aria-hidden="true" />
                  ) : tool.status === "failed" ? (
                    <AlertCircle className="h-3 w-3 text-danger" aria-hidden="true" />
                  ) : (
                    <CheckCircle2 className="h-3 w-3 text-success" aria-hidden="true" />
                  )}
                  <span className="font-medium text-ink">
                    {getToolDisplayLabel(tool.toolName, tool.status)}
                  </span>
                </div>
                {detailText && (
                  <p className={tool.status === "failed" ? "pl-4 text-danger" : "pl-4 text-ink-muted"}>
                    {detailText}
                  </p>
                )}
                {argsPreview && (
                  <pre className="ml-4 overflow-x-auto rounded bg-surface px-2 py-1 text-[11px] text-ink-muted">
                    {argsPreview}
                  </pre>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
