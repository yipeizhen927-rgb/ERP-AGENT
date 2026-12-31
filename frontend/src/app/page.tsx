"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import Sidebar from "@/components/sidebar/Sidebar";
import ChatArea from "@/components/chat/ChatArea";
import AuthGate from "@/components/auth/AuthGate";
import { useChat } from "@/hooks/useChat";
import { useHistory } from "@/hooks/useHistory";
import { getChatState, getMessages } from "@/lib/api";

export default function Home() {
  return <AuthGate><ChatWorkspace /></AuthGate>;
}

function ChatWorkspace() {
  const chat = useChat();
  const history = useHistory();
  const wasStreaming = useRef(false);
  const selection = useRef(0);
  const [drawer, setDrawer] = useState(false);
  const [opening, setOpening] = useState(false);
  const { loadThread, setError, stop } = chat;
  const refresh = history.refresh;

  useEffect(() => {
    if (wasStreaming.current && !chat.streaming) void refresh();
    wasStreaming.current = chat.streaming;
  }, [chat.streaming, refresh]);

  const openThread = useCallback(async (id: string) => {
    const version = ++selection.current;
    setDrawer(false);
    setOpening(true);
    stop();
    try {
      const [messages, state] = await Promise.all([getMessages(id), getChatState(id)]);
      if (selection.current === version) loadThread(id, messages, state.interrupt);
    } catch (err) {
      if (selection.current === version) setError(err instanceof Error ? err.message : "会话加载失败");
    } finally {
      if (selection.current === version) setOpening(false);
    }
  }, [loadThread, setError, stop]);

  function newChat() {
    selection.current++;
    setOpening(false);
    setDrawer(false);
    chat.newChat();
  }

  async function deleteThread(id: string) {
    if (!window.confirm("删除此会话及其消息？已提交的采购订单和审计记录将保留。")) return;
    try {
      await history.remove(id);
      if (id === chat.threadId) newChat();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  }

  const decide = (type: "approve" | "reject") => {
    const actions = chat.interruptData?.actions;
    if (actions?.length) chat.resumeWith({ decisions: actions.map(() => ({ type })) });
  };
  const title = history.conversations.find((c) => c.thread_id === chat.threadId)?.title;
  return (
    <div className="flex h-dvh overflow-hidden">
      {chat.error && (
        <div role="alert" className="fixed left-1/2 top-4 z-50 flex w-[min(92vw,600px)] -translate-x-1/2 items-center gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900 shadow-lg">
          <AlertTriangle size={18} className="shrink-0" />
          <span className="min-w-0 flex-1 break-words">{chat.error}</span>
          <button aria-label="关闭提示" onClick={() => setError(null)}><X size={18} /></button>
        </div>
      )}
      {drawer && <button aria-label="收起导航" onClick={() => setDrawer(false)} className="fixed inset-0 z-20 bg-slate-900/30 md:hidden" />}
      <div className={`fixed inset-y-0 left-0 z-30 md:static md:block ${drawer ? "block" : "hidden"}`}>
        <Sidebar conversations={history.conversations} activeThreadId={chat.threadId}
          searchQuery={history.searchQuery} onSearchChange={history.setSearchQuery}
          onNewChat={newChat} onSelectThread={openThread} onDeleteThread={deleteThread}
          error={history.error} onRefresh={refresh} />
      </div>
      <ChatArea
        key={chat.threadId} threadId={chat.threadId}
        title={title} onMenu={() => setDrawer(true)} opening={opening}
        messages={chat.messages} streaming={chat.streaming} thinking={chat.thinking}
        interrupted={chat.interrupted} interruptData={chat.interruptData}
        todoItems={chat.todoItems} todoVisible={chat.todoVisible}
        phase={chat.phase} phaseLabel={chat.phaseLabel}
        onSend={chat.sendMessage} onSupplement={(text) => chat.resumeWith({ supplement: text })}
        onApprove={() => decide("approve")} onReject={() => decide("reject")}
        onStop={chat.stop}
      />
    </div>
  );
}
