"use client";

import { useEffect, useState } from "react";
import { ClipboardCheck, X } from "lucide-react";
import { getApprovals, type ApprovalRecord } from "@/lib/api";

const operations: Record<string, string> = {
  order_create: "创建订单", order_update: "修改订单", order_update_status: "变更状态",
};
const results: Record<string, string> = {
  submitted: "已发起，待核对", completed: "ERP 已确认", failed: "写入失败", unknown: "结果待核对",
};

export default function ApprovalHistory({ id, streaming }: { id: string; streaming: boolean }) {
  const [open, setOpen] = useState(false);
  const [records, setRecords] = useState<ApprovalRecord[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setFailed(false);
    setRecords(null);
    getApprovals(id, controller.signal).then((items) => {
      if (!controller.signal.aborted) setRecords(items);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [id, open, streaming]);

  return <div>
    <button aria-label="审批记录" title="审批记录" aria-expanded={open}
      className="flex items-center gap-1.5 text-xs text-slate-600 hover:text-blue-700"
      onClick={() => setOpen(!open)}>
      <ClipboardCheck size={16} /><span className="hidden sm:inline">审批记录</span>
    </button>
    {open && <section aria-label="审批记录" className="absolute right-3 top-[92%] w-[min(390px,94vw)] overflow-hidden rounded-xl border border-slate-200 bg-white text-sm shadow-lg">
      <div className="flex items-center justify-between bg-slate-50 px-4 py-3 font-medium">
        订单审批记录<button onClick={() => setOpen(false)} aria-label="关闭审批记录"><X size={16} /></button>
      </div>
      <div className="max-h-[55dvh] divide-y divide-slate-100 overflow-y-auto px-4">
        {failed || !records?.length ? <p className="py-5 text-slate-500">
          {failed ? "记录读取失败，请重新打开。" : records ? "此会话还没有审批记录。" : "正在读取…"}
        </p> : records.map((record, i) => (
          <article key={i} className="space-y-2 py-4">
            {record.actions.map((a, j) => (
              <div key={j} className="flex flex-wrap items-start justify-between gap-2">
                <span className="break-all text-slate-800">{operations[a.tool] || "订单操作"} {a.order}</span>
                <span className={a.decision === "reject" ? "text-slate-600" : a.execution === "completed" ? "text-emerald-700" : "text-amber-800"}>
                  {a.decision === "reject" ? "已拒绝" : `已批准 · ${results[a.execution || ""] || "暂无回执"}`}
                </span>
              </div>
            ))}
            <time className="block text-xs text-slate-500">{new Date(record.created_at).toLocaleString("zh-CN")}</time>
            <p className="break-all text-[11px] text-slate-500">请求编号 {record.trace_id}</p>
          </article>
        ))}
      </div>
    </section>}
  </div>;
}
