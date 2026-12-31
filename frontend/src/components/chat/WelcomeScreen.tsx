"use client";

import { ArrowUpRight, Boxes, ClipboardList, Factory, PackageSearch } from "lucide-react";

const actions = [
  { icon: Boxes, name: "库存预警", hint: "查看低库存物料和补货建议", query: "查询库存预警，按缺口从大到小列出零件、现存量和建议补货量。缺少安全库存时请明确标注。" },
  { icon: ClipboardList, name: "新建采购单", hint: "补齐订单信息，核对后提交", query: "帮我创建一张采购订单，请先收集订单信息，列出明细和合计金额，等我审批后再提交。" },
  { icon: Factory, name: "供应商对比", hint: "对比供货范围和信用评级", query: "对比供应商的供货范围和信用评级，列出数据来源及缺失字段。" },
  { icon: PackageSearch, name: "在途订单", hint: "跟进已发货订单与到货日期", query: "查询已发货尚未收货的采购订单，按期望到货日期排序，提示可能延误的订单。" },
];

export default function WelcomeScreen({ onPromptClick }: { onPromptClick: (prompt: string) => void }) {
  return (
    <div className="flex min-h-0 flex-1 overflow-y-auto px-5 py-7 sm:px-10">
      <div className="m-auto w-full max-w-[704px]">
        <div className="mb-4 flex items-center gap-2 text-xs font-medium text-blue-700">
          <span className="h-0.5 w-6 bg-blue-600" />采购协作
        </div>
        <h1 className="text-[26px] font-semibold tracking-tight text-slate-950 sm:text-[32px]">今天要处理什么采购任务？</h1>
        <p className="mt-3 text-sm leading-6 text-slate-500">从库存缺口开始，或输入订单编号、零件名称和供应商信息。</p>
        <div className="mt-8 grid gap-3 sm:grid-cols-2 sm:gap-4">
          {actions.map(({ icon: Icon, name, hint, query }) => (
            <button key={name} onClick={() => onPromptClick(query)}
              className="group flex items-center gap-3.5 rounded-xl border border-slate-200 bg-white p-4 text-left shadow-[0_2px_4px_#18325504] transition hover:border-blue-300 hover:shadow-sm sm:p-5">
              <span className="rounded-xl bg-blue-50 p-3 text-blue-700"><Icon size={21} strokeWidth={1.7} /></span>
              <span className="min-w-0 flex-1">
                <span className="block text-[15px] font-medium text-slate-900">{name}</span>
                <span className="mt-1.5 block text-xs leading-5 text-slate-500">{hint}</span>
              </span>
              <ArrowUpRight size={16} className="shrink-0 text-slate-400 transition group-hover:text-blue-700" />
            </button>
          ))}
        </div>
        <p className="mt-7 text-xs leading-5 text-slate-500">创建、修改订单或变更状态前，你会看到待确认的操作明细。</p>
      </div>
    </div>
  );
}
