"use client";

import { useRef, useState, useCallback, useEffect } from "react";
import { Conversation } from "@/lib/types";
import { getConversations, deleteConversation } from "@/lib/api";

export function useHistory() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [error, setError] = useState("");
  const latest = useRef(0);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");

  const refresh = useCallback(async () => {
    const id = ++latest.current;
    setLoading(true);
    try {
      const data = await getConversations();
      if (latest.current !== id) return;
      setError("");
      setConversations(data);
    } catch {
      if (latest.current === id) setError("会话列表加载失败");
    } finally {
      if (latest.current === id) setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    // 窗口获得焦点时自动刷新（解决后端重启后历史不显示问题）
    const onFocus = () => refresh();
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
    };
  }, [refresh]);

  const remove = useCallback(
    async (threadId: string) => {
      await deleteConversation(threadId);
      latest.current++;
      setLoading(false);
      setConversations((prev) => prev.filter((c) => c.thread_id !== threadId));
    },
    []
  );

  const filtered = searchQuery.trim()
    ? conversations.filter((c) =>
        c.title.toLowerCase().includes(searchQuery.toLowerCase())
      )
    : conversations;

  return {
    conversations: filtered,
    loading, error,
    searchQuery,
    setSearchQuery,
    refresh,
    remove,
  };
}
