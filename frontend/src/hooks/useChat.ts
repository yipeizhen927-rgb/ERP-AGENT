"use client";

import { useState, useCallback, useRef } from "react";
import { v4 as uuidv4 } from "uuid";
import { ChatMessage, ToolCallInfo, SSEEvent, InterruptData, TodoItem } from "@/lib/types";
import { streamChat, resumeChat } from "@/lib/api";
import { useSSE } from "./useSSE";

export type HarnessPhase = "idle" | "thinking" | "planning" | "executing" | "reviewing" | "done";

export function useChat() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [interrupted, setInterrupted] = useState(false);
  const [interruptData, setInterruptData] = useState<InterruptData | null>(null);
  const [threadId, setThreadId] = useState<string>(uuidv4());
  const [error, setError] = useState<string | null>(null);
  const [todoItems, setTodoItems] = useState<TodoItem[]>([]);
  const [todoVisible, setTodoVisible] = useState(false);
  const [phase, setPhase] = useState<HarnessPhase>("idle");
  const [phaseLabel, setPhaseLabel] = useState("");
  const busy = useRef(false);
  const assistantId = useRef("");

  const assistantMsgRef = useRef<string>("");
  const toolCallsRef = useRef<ToolCallInfo[]>([]);
  const resetAssistantState = useCallback(() => {
    assistantId.current = uuidv4();
    assistantMsgRef.current = "";
    toolCallsRef.current = [];
  }, []);

  const updateAssistantMessage = useCallback(() => {
    const updated: ChatMessage = {
      id: assistantId.current, role: "assistant", content: assistantMsgRef.current,
      toolCalls: [...toolCallsRef.current], timestamp: Date.now(),
    };
    setMessages((prev) => prev.at(-1)?.id === updated.id
      ? [...prev.slice(0, -1), updated]
      : [...prev, updated]);
  }, []);

  const handleEvent = useCallback(
    (event: SSEEvent) => {
      switch (event.type) {
        case "token":
          if (!assistantMsgRef.current && !event.content.trim()) break;
          assistantMsgRef.current += event.content;
          updateAssistantMessage();
          break;

        case "tool_start": {
          const tc: ToolCallInfo = {
            id: event.id,
            name: event.name,
            args: "",
            status: "running",
          };
          toolCallsRef.current = [...toolCallsRef.current, tc];
          updateAssistantMessage();
          break;
        }

        case "tool_args": {
          toolCallsRef.current = toolCallsRef.current.map((tc) =>
            tc.id === event.id
              ? { ...tc, args: tc.args + event.args }
              : tc
          );
          updateAssistantMessage();
          break;
        }

        case "tool_result": {
          if (!toolCallsRef.current.some(tc => tc.id === event.id)) break;
          toolCallsRef.current = toolCallsRef.current.map((tc) =>
            tc.id === event.id
              ? { ...tc, result: event.content, status: event.uncertain ? "unknown" as const : event.failed ? "error" as const : "done" as const }
              : tc
          );
          updateAssistantMessage();
          break;
        }

        case "tool_end": {
          if (!toolCallsRef.current.some(tc => tc.id === event.id)) break;
          toolCallsRef.current = toolCallsRef.current.map((tc) =>
            tc.id === event.id && tc.status === "running" ? { ...tc, status: "done" as const } : tc
          );
          updateAssistantMessage();
          break;
        }

        case "interrupt":
          setInterrupted(true);
          // 后端 interrupt 事件字段是平铺的（interrupt_type/missing_fields/...），不是嵌套 data
          setInterruptData(event as InterruptData);
          break;

        case "thinking":
          if (event.status === "start") {
            setThinking(true);
            setPhase("thinking");
            setPhaseLabel("💭 深度思考中");
          } else {
            setThinking(false);
          }
          break;

        case "phase":
          setPhase(event.phase as HarnessPhase);
          setPhaseLabel(event.label);
          break;

        case "review_result":
          if (event.verdict === "satisfied") {
            setPhaseLabel("✅ 评审通过");
          } else if (event.verdict === "needs_revision") {
            setPhaseLabel("🔁 评审未通过，正在修订");
          } else {
            setPhaseLabel(`评审结果：${event.verdict}`);
          }
          break;

        case "revision":
          // 评审未通过：丢弃当前草稿，等待修订稿，避免草稿与修订稿拼接
          assistantMsgRef.current = "";
          toolCallsRef.current = [];
          setPhaseLabel("🔁 评审未通过，正在修订...");
          updateAssistantMessage();
          break;

        case "todo_update": {
          // 新格式：后端直接发送 todos 数组
          if (event.todos && Array.isArray(event.todos)) {
            const items: TodoItem[] = event.todos.map((t) => ({
              id: t.id || `todo-${Math.random().toString(36).slice(2)}`,
              content: t.content || "",
              status: (t.status as TodoItem["status"]) || "pending",
            }));
            setTodoItems(items);
            setTodoVisible(true);
          } else if (event.status_change === "executing") {
            // 执行阶段：将所有 pending 改为 in_progress
            setTodoItems((prev) =>
              prev.map((item) =>
                item.status === "pending" ? { ...item, status: "in_progress" as const } : item
              )
            );
          } else if (event.args) {
            // 兼容旧格式
            try {
              const args = JSON.parse(event.args);
              if (args.todos && Array.isArray(args.todos)) {
                const items: TodoItem[] = args.todos.map((t: Record<string, unknown>, i: number) => ({
                  id: (t.id as string) || `todo-${i}`,
                  content: (t.content as string) || "",
                  status: (t.status as TodoItem["status"]) || "pending",
                }));
                setTodoItems(items);
                setTodoVisible(true);
              }
            } catch {
              // 解析失败静默处理
            }
          }
          break;
        }

        case "done":
          if (toolCallsRef.current.some(t => t.status === "running")) {
            toolCallsRef.current = toolCallsRef.current.map(t => t.status === "running"
              ? { ...t, status: event.interrupted ? "paused" : "unknown" } : t);
            updateAssistantMessage();
          }
          setThinking(false);
          setPhase(event.interrupted ? "idle" : "done");
          setPhaseLabel(event.interrupted ? "等待处理" : "已完成");
          setInterrupted(event.interrupted);
          if (!event.interrupted) setInterruptData(null);
          break;
      }
    },
    [updateAssistantMessage]
  );

  const { start, abort } = useSSE({
    onEvent: handleEvent,
    onError: (err) => {
      busy.current = false;
      setError(err.message);
      setThinking(false);
      setPhase("idle");
      setStreaming(false);
    },
    onComplete: () => {
      busy.current = false;
      setStreaming(false);
    },
  });

  const sendMessage = useCallback(
    (content: string) => {
      if (!content.trim() || busy.current || interrupted) return;
      busy.current = true;
      setError(null);
      setInterrupted(false);
      setInterruptData(null);
      setThinking(false);
      setTodoItems([]);
      setTodoVisible(false);
      setPhase("idle");
      setPhaseLabel("");
      resetAssistantState();

      const userMsg: ChatMessage = {
        id: uuidv4(),
        role: "user",
        content: content.trim(),
        timestamp: Date.now(),
      };
      setMessages((prev) => [...prev, userMsg]);
      setStreaming(true);

      start((onChunk, signal) =>
        streamChat(
          {
            message: content.trim(),
            thread_id: threadId,
          },
          onChunk,
          signal
        )
      );
    },
    [threadId, interrupted, start, resetAssistantState]
  );

  const resumeWith = useCallback(
    (resumeData: Record<string, unknown>) => {
      if (busy.current || !interruptData) return;
      busy.current = true;
      setError(null);
      setStreaming(true);
      resetAssistantState();

      start((onChunk, signal) =>
        resumeChat(
          { thread_id: threadId, interrupt_id: interruptData.interrupt_id, resume_data: resumeData },
          onChunk,
          signal
        )
      );
    },
    [threadId, start, resetAssistantState, interruptData]
  );

  const stop = useCallback(() => {
    abort();
    busy.current = false;
    setStreaming(false);
    setThinking(false);
    setPhase("idle");
    setPhaseLabel("");
    setTodoItems([]);
    setTodoVisible(false);
  }, [abort]);

  const loadThread = useCallback(
    (id: string, msgs: ChatMessage[], pending: InterruptData | null = null) => {
      stop();
      setThreadId(id);
      setMessages(msgs);
      setInterrupted(!!pending);
      setInterruptData(pending);
      setError(null);
      resetAssistantState();
    },
    [stop, resetAssistantState]
  );
  const newChat = useCallback(() => loadThread(uuidv4(), []), [loadThread]);

  return {
    messages,
    streaming,
    thinking,
    interrupted,
    interruptData,
    threadId,
    error, setError,
    todoItems,
    todoVisible,
    phase,
    phaseLabel,
    sendMessage,
    resumeWith,
    newChat,
    loadThread,
    abort,
    stop,
  };
}
