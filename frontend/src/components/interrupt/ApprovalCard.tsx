"use client";

import { Check, ShieldCheck, X } from "lucide-react";
import type { InterruptData } from "@/lib/types";

interface Props {
  data: InterruptData;
  reviewOnly?: boolean;
  busy?: boolean;
  onApprove: () => void;
  onReject: () => void;
}

const operations: Record<string, string> = {
  order_create: "创建采购订单", order_update: "修改采购订单", order_update_status: "变更订单状态",
};
const fields: Record<string, string> = {
  expected_version: "订单版本", id: "订单 ID", orderNumber: "订单编号", supplierId: "供应商 ID", expectedDeliveryDate: "期望到货",
  warehouseLocation: "收货仓库", remark: "备注", status: "目标状态",
};
const statuses = ["待审核", "已审核", "已发货", "已收货", "已完成"];
const currency = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY" });

export default function ApprovalCard({ data, onApprove, onReject, reviewOnly, busy }: Props) {
  const actions = data.actions ?? [];
  const blocked = !data.can_approve || !actions.length || actions.some(a => a.error || !a.order_data);
  const scope = actions.length > 1 ? `全部 ${actions.length} 项` : "执行";
  return (
    <section aria-label="采购审批" className="mx-auto w-full max-w-3xl rounded-xl border border-blue-200 bg-white shadow-sm">
      <header className="flex items-center gap-2 rounded-t-xl border-b border-blue-100 bg-blue-50 px-5 py-3 text-sm font-semibold text-blue-900">
        <ShieldCheck size={18} />请核对以下操作
        <span className="ml-auto text-xs font-normal">尚未提交 ERP</span>
      </header>
      <div className="max-h-[42dvh] divide-y divide-slate-200 overflow-y-auto px-5">
        {actions.map(({tool_name, order_data: order = {}, error}, index) => {
          const lines = (order.orderDetail ?? []) as Record<string, unknown>[];
          return <article className="py-4 text-sm" key={index}>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="font-semibold text-slate-900">{operations[tool_name] || "未知操作"}</h3>
              {order.totalAmount !== undefined && <p className="text-xs text-slate-500">合计 <strong className="ml-1 text-lg font-semibold tabular-nums text-slate-950">{currency.format(Number(order.totalAmount))}</strong></p>}
            </div>
            {error && <p className="mt-2 text-red-700">{error}，请拒绝后更正订单。</p>}
            <dl className="mt-3 grid gap-x-4 gap-y-2 text-xs sm:grid-cols-2">
              {Object.entries(order).filter(([k]) => fields[k]).map(([k, value]) => (
                <div key={k} className="flex gap-3"><dt className="w-16 shrink-0 text-slate-500">{fields[k]}</dt>
                  <dd className="min-w-0 whitespace-pre-wrap break-all text-slate-900">{k === "status" ? statuses[Number(value)] : String(value)}</dd>
                </div>
              ))}
            </dl>
            {!!lines.length && <div className="mt-4 overflow-x-auto">
              <table className="w-full whitespace-nowrap text-right text-xs tabular-nums">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>{["零件 ID", "数量", "单价", "小计", "备注"].map(label => <th key={label} className="px-2 py-2 text-right font-medium first:text-left">{label}</th>)}</tr>
                </thead>
                <tbody>{lines.map((line, idx) => (
                  <tr key={idx} className="border-b border-slate-100">
                    <td className="p-2 text-left">{String(line.partId)}</td>
                    <td className="p-2">{String(line.quantity)}</td>
                    <td className="p-2">{currency.format(Number(line.unitPrice))}</td>
                    <td className="p-2">{currency.format(Number(line.quantity) * Number(line.unitPrice))}</td>
                    <td className="max-w-48 whitespace-normal break-words p-2">{String(line.remark ?? "—")}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>}
          </article>;
        })}
      </div>
      {data.review && <p className="px-5 pb-3 text-xs text-blue-900">
        {data.review.state === "approved" ? "独立复核已通过，请核对后提交 ERP。"
          : data.review.state === "rejected" ? "复核已驳回，请取消并修改订单。"
          : data.review.state === "pending"
            ? (data.review.next_role === "finance_approver" ? "等待财务复核" : "等待部门采购复核") + "，重新打开会话可刷新进度。"
            : "已处理，请查看审批记录。"}
      </p>}
      {!data.review && !data.can_approve && <p className="px-5 pb-3 text-xs text-amber-800">当前账号没有采购审批权限，可拒绝本次操作。</p>}
      <footer className="flex justify-end gap-3 border-t border-slate-100 px-5 py-3">
        <button disabled={busy} onClick={onReject} className="flex items-center gap-1 rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:border-red-300 hover:text-red-600"><X size={15} />{data.review ? "取消申请" : "拒绝"}</button>
        <button onClick={onApprove} disabled={blocked || busy} className="flex items-center gap-1 rounded-lg bg-blue-700 px-4 py-2 text-sm text-white hover:bg-blue-800 disabled:opacity-40"><Check size={15} />{reviewOnly ? "复核通过" : data.review ? "提交 ERP" : "批准" + scope}</button>
      </footer>
    </section>
  );
}
