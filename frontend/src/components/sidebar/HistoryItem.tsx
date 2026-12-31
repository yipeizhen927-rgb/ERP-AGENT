"use client";

import { MessageSquare, Trash2, Clock3 } from "lucide-react";
import type { Conversation } from "@/lib/types";

interface Props {
  conversation: Conversation;
  active: boolean;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}

export default function HistoryItem({ conversation, active, onSelect, onDelete }: Props) {
  const { thread_id, pending, title } = conversation;
  return (
    <div className={`group mx-2 flex items-center gap-1 rounded-lg px-2 ${active ? "bg-blue-100/80 text-blue-800" : "text-slate-700 hover:bg-slate-100"}`}>
      <button className="flex min-w-0 flex-1 items-center gap-2 py-3 text-left" title={title} onClick={() => onSelect(thread_id)}>
        {pending ? <Clock3 size={15} className="shrink-0 text-amber-600" /> : <MessageSquare size={15} className="shrink-0 text-slate-400" />}
        <span className="flex-1 truncate text-sm">{title}</span>
        {pending && <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-800">待处理</span>}
      </button>
      <button aria-label={`删除会话 ${title}`} onClick={() => onDelete(thread_id)} className="p-1 text-slate-400 hover:text-red-600 focus:opacity-100 md:opacity-0 md:group-hover:opacity-100">
        <Trash2 size={14} />
      </button>
    </div>
  );
}
