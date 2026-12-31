"use client";

import { useRef, useCallback, useEffect } from "react";
import { SSEParser } from "@/lib/sse-parser";
import type { SSEEvent } from "@/lib/types";

interface Options {
  onEvent: (event: SSEEvent) => void;
  onError: (error: Error) => void;
  onComplete: () => void;
}

export function useSSE({ onEvent, onError, onComplete }: Options) {
  const active = useRef<AbortController | null>(null);
  const abort = useCallback(() => {
    active.current?.abort();
    active.current = null;
  }, []);
  useEffect(() => abort, [abort]);

  const start = useCallback(
    async (fetchFn: (onChunk: (c: string) => void, signal: AbortSignal) => Promise<void>) => {
      abort();
      const controller = new AbortController();
      active.current = controller;
      const parser = new SSEParser();
      let done = false;
      function publish(events: SSEEvent[]) {
        for (const event of events) {
          if (controller.signal.aborted || done) return;
          if (event.type === "error") {
            throw new Error(event.message + (event.trace_id ? `（请求编号 ${event.trace_id}）` : ""));
          }
          done = event.type === "done";
          onEvent(event);
        }
      }
      try {
        await fetchFn((chunk) => publish(parser.parse(chunk)), controller.signal);
        if (controller.signal.aborted) return;
        publish(parser.flush());
        if (!done) throw new Error("连接意外中断，请重新打开会话核对执行结果。");
        onComplete();
      } catch (err) {
        if (controller.signal.aborted) return;
        controller.abort();
        onError(err instanceof Error ? err : new Error(String(err)));
      } finally {
        if (active.current === controller) active.current = null;
      }
    }, [abort, onEvent, onError, onComplete]
  );
  return { start, abort };
}
