"use client";

import React, { useState } from "react";
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { getToolDisplayLabel, type PaginationMeta, type ToolActivityItem } from "@/lib/api/chat-types";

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

function readPagination(resultData?: Record<string, unknown>): PaginationMeta | null {
  if (!resultData || typeof resultData.pagination !== "object" || resultData.pagination === null) {
    return null;
  }
  const pg = resultData.pagination as Record<string, unknown>;
  if (
    typeof pg.page === "number" &&
    typeof pg.page_size === "number" &&
    typeof pg.total === "number" &&
    typeof pg.total_pages === "number" &&
    pg.total_pages > 1
  ) {
    return {
      page: pg.page,
      page_size: pg.page_size,
      total: pg.total,
      total_pages: pg.total_pages,
    };
  }
  return null;
}

function summarizePaginatedItems(tool: ToolActivityItem): string[] {
  const data = tool.resultData;
  if (!data) return [];
  if (tool.toolName === "search_restaurants" && Array.isArray(data.items)) {
    return data.items
      .filter((it): it is Record<string, unknown> => typeof it === "object" && it !== null)
      .map((it) => {
        const name = typeof it.name === "string" ? it.name : "Restaurant";
        const cuisine = typeof it.cuisine === "string" ? it.cuisine : "";
        const eta = typeof it.eta_minutes === "number" ? `~${it.eta_minutes} min` : "";
        return [name, cuisine, eta].filter(Boolean).join(" · ");
      });
  }
  if (tool.toolName === "get_menu" && Array.isArray(data.dishes)) {
    return data.dishes
      .filter((d): d is Record<string, unknown> => typeof d === "object" && d !== null)
      .map((d) => {
        const name = typeof d.name === "string" ? d.name : "Dish";
        const rupees =
          typeof d.price_paise === "number" ? `₹${Math.round(d.price_paise / 100)}` : "";
        return [name, rupees].filter(Boolean).join(" · ");
      });
  }
  return [];
}

export function ToolActivityStrip({
  tools,
  onPaginateTool,
  paginatingToolId,
  pageErrorByTool,
}: {
  tools: ToolActivityItem[];
  onPaginateTool?: (tool: ToolActivityItem, targetPage: number) => void;
  paginatingToolId?: string | null;
  pageErrorByTool?: Record<string, string>;
}) {
  const [expanded, setExpanded] = useState(false);

  if (tools.length === 0) return null;

  const runningTool = tools.find((t) => t.status === "running");
  const failedCount = tools.filter((t) => t.status === "failed").length;
  const headerLabel = runningTool
    ? `${getToolDisplayLabel(runningTool.toolName, "running")}…`
    : failedCount > 0
      ? `${tools.length} step${tools.length === 1 ? "" : "s"} (${failedCount} failed)`
      : `${tools.length} step${tools.length === 1 ? "" : "s"} completed`;

  const paginatedTools = onPaginateTool
    ? tools.filter(
        (t) =>
          t.status === "completed" &&
          (t.toolName === "search_restaurants" || t.toolName === "get_menu") &&
          readPagination(t.resultData) !== null
      )
    : [];

  return (
    <div className="mb-2.5 space-y-2">
      <div className="rounded-[var(--radius-control)] border border-border bg-surface-muted/70 text-xs">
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

      {paginatedTools.map((tool) => {
        const pg = readPagination(tool.resultData);
        if (!pg) return null;
        const isBusy = paginatingToolId === tool.toolCallId;
        const previewLines = tool.paginatedViaRest ? summarizePaginatedItems(tool) : [];
        const errText = pageErrorByTool?.[tool.toolCallId];
        return (
          <div
            key={`pager-${tool.toolCallId}`}
            data-testid={`tool-pagination-${tool.toolCallId}`}
            className="rounded-[var(--radius-control)] border border-border bg-surface px-3 py-2 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-ink-secondary">
                {tool.toolName === "search_restaurants" ? "Restaurants" : "Menu items"} · Page{" "}
                <strong className="text-ink">{pg.page}</strong> of {pg.total_pages} ({pg.total}{" "}
                total)
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={isBusy || pg.page <= 1}
                  onClick={() => onPaginateTool?.(tool, pg.page - 1)}
                  className="min-h-7 rounded border border-border bg-surface-muted px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:text-ink disabled:opacity-45"
                >
                  Previous page
                </button>
                <button
                  type="button"
                  disabled={isBusy || pg.page >= pg.total_pages}
                  onClick={() => onPaginateTool?.(tool, pg.page + 1)}
                  className="min-h-7 rounded border border-border bg-surface-muted px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:text-ink disabled:opacity-45"
                >
                  {isBusy ? "Loading…" : "Next page"}
                </button>
              </div>
            </div>
            {errText && <p className="mt-1.5 text-[11px] text-danger">{errText}</p>}
            {previewLines.length > 0 && (
              <ul className="mt-2 space-y-1 border-t border-border pt-1.5 text-[11px] text-ink-secondary">
                {previewLines.map((line, i) => (
                  <li key={`${tool.toolCallId}-item-${i}`}>{line}</li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}
