"use client";

import { PanelLeft } from "lucide-react";
import { useState } from "react";
import { ChatMessage, InterruptData, TodoItem } from "@/lib/types";
import MessageList from "./MessageList";
import WelcomeScreen from "./WelcomeScreen";
import InputBar from "./InputBar";
import ThinkingIndicator from "./ThinkingIndicator";
import TodoListPanel from "./TodoListPanel";
import HarnessPhaseBar from "./HarnessPhaseBar";
import InterruptBanner from "@/components/interrupt/InterruptBanner";
import ReviewInbox from "./ReviewInbox";
import ApprovalHistory from "./ApprovalHistory";
import UserMenu from "@/components/auth/UserMenu";

interface Props {
  messages: ChatMessage[];
  streaming: boolean;
  thinking: boolean;
  interrupted: boolean;
  interruptData: InterruptData | null;
  todoItems: TodoItem[];
  todoVisible: boolean;
  title?: string;
  threadId: string;
  opening: boolean;
  onMenu: () => void;
  phase: string;
  phaseLabel: string;
  onSend: (msg: string) => void;
  onSupplement: (text: string) => void;
  onApprove: () => void;
  onReject: () => void;
  onStop: () => void;
}

export default function ChatArea({
  messages,
  streaming,
  thinking,
  interrupted,
  interruptData,
  todoItems,
  todoVisible,
  title, threadId, opening, onMenu,
  phase,
  phaseLabel,
  onSend,
  onSupplement,
  onApprove,
  onReject,
  onStop,
}: Props) {
  const [showProcess, setShowProcess] = useState(false);
  const hasMessages = messages.length > 0 || interrupted;
  if (opening) return <main className="m-auto text-sm text-slate-500">正在读取会话…</main>;

  return (
    <main className="flex-1 flex flex-col h-dvh bg-[#fafbfd] min-w-0">
      {/* 顶部工具栏（默认只展示结果，执行过程按需展开） */}
      <div className="relative z-10 flex items-center justify-between gap-3 px-4 sm:px-6 py-3 border-b border-gray-100 bg-white/80 backdrop-blur-sm">
        <button className="text-slate-600 md:hidden" aria-label="打开会话列表" onClick={onMenu}><PanelLeft size={20} /></button>
        <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-800">{title || "新会话"}</span>
        <div className="flex items-center gap-3">
          <ReviewInbox />
          {hasMessages && <ApprovalHistory id={threadId} streaming={streaming} />}
          <button
            onClick={() => setShowProcess((v) => !v)}
            className={`rounded-md px-2 py-1 text-[11px] transition-colors ${
              showProcess
                ? "bg-blue-50 text-blue-600"
                : "text-gray-500 hover:bg-gray-100"
            }`}
          >
            {showProcess ? "隐藏执行过程" : "查看执行过程"}
          </button>
          <UserMenu />
        </div>
      </div>

      {/* 任务计划：默认隐藏，点击“查看执行过程”才展示 */}
      <TodoListPanel items={todoItems} visible={todoVisible && showProcess} />

      {/* 阶段指示器：默认隐藏 */}
      <HarnessPhaseBar
        phase={phase}
        phaseLabel={phaseLabel}
        visible={showProcess && (streaming || phase === "done")}
      />

      {/* 消息区域 / 欢迎页 */}
      {hasMessages ? (
        <MessageList messages={messages} streaming={streaming} />
      ) : (
        <WelcomeScreen onPromptClick={onSend} />
      )}

      {/* 深度思考动画 */}
      {thinking && <ThinkingIndicator visible={thinking} />}

      {/* 中断交互区 */}
      {interrupted && interruptData && !streaming && (
        <div className="max-h-[75dvh] overflow-y-auto px-3 pb-5">
        <InterruptBanner
          key={interruptData.interrupt_id}
          data={interruptData}
          onSupplement={onSupplement}
          onApprove={onApprove}
          onReject={onReject}
        />
        </div>
      )}

      {/* 输入区 */}
      {(!interrupted || streaming) && <InputBar
        onSend={onSend}
        disabled={streaming}
        streaming={streaming}
        onStop={onStop}
      />}
    </main>
  );
}
