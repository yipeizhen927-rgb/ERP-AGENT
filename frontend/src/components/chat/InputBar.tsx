"use client";

import { useState, useRef, useCallback } from "react";
import { Send, Square } from "lucide-react";

interface Props {
  onSend: (message: string) => void;
  disabled?: boolean;
  streaming?: boolean;
  onStop?: () => void;
}

export default function InputBar({
  onSend,
  disabled,
  streaming = false,
  onStop,
}: Props) {
  const [input, setInput] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const handleSend = useCallback(() => {
    if (!input.trim() || disabled) return;
    onSend(input);
    setInput("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
  }, [input, disabled, onSend]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (!e.nativeEvent.isComposing && e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    const el = e.target;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 120) + "px";
  };

  return (
    <div className="px-6 pb-4 pt-2">
      <div className="max-w-3xl mx-auto">
        <div className="flex items-end gap-2 bg-white border border-gray-200 rounded-xl px-4 py-3 shadow-sm focus-within:border-blue-400 focus-within:ring-2 focus-within:ring-blue-500/10 transition-all">
          <textarea
            ref={textareaRef}
            value={input}
            onChange={handleInput}
            onKeyDown={handleKeyDown}
            placeholder={disabled ? "AI 正在回答，可点击右侧停止..." : "输入采购需求、订单编号或零件名称"}
            rows={1}
            maxLength={16384}
            aria-label="采购需求"
            className="flex-1 resize-none outline-none text-sm text-gray-800 placeholder-gray-400 max-h-[120px]"
          />
          {streaming && onStop ? (
            <button
              onClick={onStop}
              title="停止生成"
              className="shrink-0 p-2 bg-red-500 hover:bg-red-600 text-white rounded-lg transition-colors"
            >
              <Square size={16} />
            </button>
          ) : (
            <button
              onClick={handleSend}
              disabled={disabled || !input.trim()}
              aria-label="发送"
              className="shrink-0 p-2 bg-[#2563EB] hover:bg-[#1D4ED8] disabled:bg-gray-300 text-white rounded-lg transition-colors"
            >
              <Send size={16} />
            </button>
          )}
        </div>
        <p className="text-center text-[11px] text-gray-400 mt-2">
          Enter 发送 · Shift + Enter 换行 · 请核对采购信息后再批准
        </p>
      </div>
    </div>
  );
}
