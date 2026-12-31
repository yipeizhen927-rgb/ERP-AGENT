"use client";

import { useRef, useState } from "react";
import { getReviews, voteReview, type ReviewTask } from "@/lib/api";
import ApprovalCard from "../interrupt/ApprovalCard";

export default function ReviewInbox() {
  const dialog = useRef<HTMLDialogElement>(null);
  const [tasks, setTasks] = useState<ReviewTask[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function update(task?: ReviewTask, decision?: "approve" | "reject") {
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      if (task && decision) {
        await voteReview(task, decision);
        setTasks(items => items.filter(item => item._id !== task._id));
      }
      setTasks(await getReviews());
    } catch (e) {
      setError(e instanceof Error ? e.message : "请刷新复核列表");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <button className="shrink-0 text-xs text-slate-700 hover:text-blue-700"
      onClick={() => { dialog.current?.showModal(); void update(); }}>待我复核</button>
    <dialog ref={dialog} className="m-auto max-h-[88dvh] w-[min(820px,95vw)] rounded-xl bg-slate-50 p-4 shadow-xl backdrop:bg-slate-900/30">
      <div className="mb-4 flex items-center gap-4">
        <h2 className="mr-auto font-semibold">部门采购复核</h2>
        <button disabled={busy} className="text-sm text-blue-700" onClick={() => void update()}>刷新</button>
        <button onClick={() => dialog.current?.close()}>关闭</button>
      </div>
      {error && <p role="alert" className="py-2 text-sm text-red-700">{error}</p>}
      {busy && <p role="status">正在处理…</p>}
      {!busy && !tasks.length && !error && <p className="py-8 text-center text-slate-600">当前没有待你复核的申请</p>}
      {tasks.map(task => <div key={task._id} className="mb-5">
        <p className="mb-2 text-sm">{task.next_role === "finance_approver" ? "财务复核" : "采购复核"} · 申请人 {task.owner} · {new Date(task.created_at).toLocaleString("zh-CN")}</p>
        <ApprovalCard reviewOnly busy={busy}
          data={{ actions: task.actions, interrupt_id: task._id, interrupt_type: "hitl_approval", can_approve: true }}
          onApprove={() => void update(task, "approve")} onReject={() => void update(task, "reject")} />
      </div>)}
    </dialog>
  </>;
}
