"use client";

import { useEffect, useState } from "react";
import { BASE_URL } from "@/lib/api";
import { Conversation } from "@/lib/types";
import Logo from "./Logo";
import NewChatButton from "./NewChatButton";
import SearchBox from "./SearchBox";
import HistoryList from "./HistoryList";

interface Props {
  error: string;
  onRefresh: () => void;
  conversations: Conversation[];
  activeThreadId: string;
  searchQuery: string;
  onSearchChange: (v: string) => void;
  onNewChat: () => void;
  onSelectThread: (id: string) => void;
  onDeleteThread: (id: string) => void;
}

export default function Sidebar({
  conversations, error, onRefresh,
  activeThreadId,
  searchQuery,
  onSearchChange,
  onNewChat,
  onSelectThread,
  onDeleteThread,
}: Props) {
  const [demo, setDemo] = useState(false);
  useEffect(() => {
    fetch(BASE_URL + "/auth/config", {cache: "no-store"}).then(r => r.json()).then(data => setDemo(!!data.demo)).catch(() => {});
  }, []);
  return (
    <aside className="w-[min(85vw,268px)] h-dvh flex flex-col bg-[#F9FAFB] border-r border-gray-200 shrink-0">
      <Logo />
      <NewChatButton onClick={onNewChat} />
      <SearchBox value={searchQuery} onChange={onSearchChange} />
      <div className="mt-4 flex justify-between px-5 pb-2 text-xs font-medium text-slate-500">
        <span>最近会话</span><button onClick={onRefresh} className="hover:text-blue-700">刷新</button>
      </div>
      {error && <p role="alert" className="px-5 py-2 text-xs text-red-700">{error}</p>}
      <HistoryList
        conversations={conversations}
        activeThreadId={activeThreadId}
        onSelect={onSelectThread}
        onDelete={onDeleteThread}
      />
      <div className="px-4 py-3 border-t border-gray-200">
        <span className="text-[11px] text-gray-400">{demo ? "本地演示 · 模拟数据" : "采购管理 · 订单与供应商"}</span>
      </div>
    </aside>
  );
}
