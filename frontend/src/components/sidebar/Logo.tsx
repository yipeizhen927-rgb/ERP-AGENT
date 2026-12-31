import { Boxes } from "lucide-react";

export default function Logo() {
  return (
    <div className="flex items-center gap-3 px-5 py-6">
      <div className="rounded-xl bg-blue-700 p-2.5 text-white"><Boxes size={21} /></div>
      <div className="text-base font-semibold text-slate-900">采购工作台
        <span className="mt-0.5 block text-[10px] font-medium tracking-[0.12em] text-slate-500">ERP PROCUREMENT</span>
      </div>
    </div>
  );
}
