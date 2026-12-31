"use client";

import { useEffect, useState } from "react";
import { ArrowRight, Boxes, KeyRound, ShieldCheck } from "lucide-react";
import { setToken } from "@/lib/auth";
import { BASE_URL, verifyToken } from "@/lib/api";

export default function LoginScreen({ onLogin }: { onLogin: () => void }) {
  const [demo, setDemo] = useState(false);
  const [dev, setDev] = useState(false);
  const [useToken, setUseToken] = useState(true);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    fetch(BASE_URL + "/auth/config", { signal: abort.signal, cache: "no-store" })
      .then((r) => r.json()).then((data) => {
        setDemo(!!data.demo);
        setDev(!!data.development);
        setUseToken(!data.development);
      }).catch(() => {
        if (!abort.signal.aborted) setError("采购服务暂时无法连接，请检查后端服务。");
      });
    return () => abort.abort();
  }, [retry]);

  async function signIn(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (loading) return;
    setLoading(true);
    setError("");
    try {
      const form = new FormData(event.currentTarget);
      let token = String(form.get("token") || "").trim();
      if (dev && !useToken) {
        const params = new URLSearchParams();
        for (const [key, value] of form) params.set(key, String(value).trim());
        const response = await fetch(`${BASE_URL}/auth/dev-token?${params}`, { method: "POST" });
        if (!response.ok) throw new Error("请检查租户和账号标识，仅支持字母、数字及常用标识符。");
        token = (await response.json()).token;
      }
      if (!token) throw new Error("请输入有效的访问令牌");
      await verifyToken(token);
      setToken(token);
      onLogin();
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      setLoading(false);
    }
  }

  const input = "mt-2 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-900 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-100";
  return (
    <main className="flex min-h-dvh items-center justify-center bg-[#f3f6fa] px-5 py-10">
      <section className="w-full max-w-[420px]">
        <div className="mb-7 flex items-center justify-center gap-2.5 text-lg font-semibold tracking-tight text-slate-900">
          <div className="rounded-xl bg-blue-700 p-2.5 text-white"><Boxes size={23} /></div>
          采购工作台
        </div>
        <form onSubmit={signIn} className="rounded-2xl border border-slate-200 bg-white p-7 shadow-[0_8px_30px_#17345e09] sm:p-8">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h1 className="text-xl font-semibold text-slate-950">登录工作台</h1>
            {dev && <span className="rounded bg-amber-50 px-2 py-1 text-xs text-amber-800">{demo ? "本地演示 · 模拟数据" : "开发环境"}</span>}
          </div>
          <p className="mb-6 text-sm leading-6 text-slate-500">{useToken ? "使用组织签发的访问令牌登录。" : "使用本地测试身份体验采购查询与审批。"}</p>
          {useToken ? (
            <label className="block text-sm font-medium text-slate-700">访问令牌
              <input className={input} type="password" autoComplete="off" required name="token" placeholder="粘贴访问令牌" />
            </label>
          ) : (
            <div className="space-y-4">
              {[["租户", "tenant_id", "default"], ["账号", "user_id", "user-001"], ["姓名", "username", "采购员"]].map(([label, name, value]) => (
                <label key={name} className="block text-sm font-medium text-slate-700">{label}
                  <input className={input} name={name} defaultValue={value} maxLength={96} required />
                </label>
              ))}
            </div>
          )}
          {error && <p role="alert" className="mt-4 break-words text-sm text-red-700">{error}
            <button type="button" className="ml-2 underline" onClick={() => {setError(""); setRetry(retry + 1);}}>重新连接</button>
          </p>}
          <button disabled={loading} className="mt-6 flex w-full items-center justify-center gap-2 rounded-lg bg-blue-700 py-3 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50">
            {loading ? "正在登录…" : "进入工作台"} <ArrowRight size={16} />
          </button>
          {dev && <button type="button" className="mx-auto mt-5 flex items-center gap-1.5 text-sm text-slate-600 hover:text-blue-700"
            onClick={() => { setUseToken(!useToken); setError(""); }}><KeyRound size={14} />{useToken ? "使用测试账号" : "使用访问令牌"}</button>}
        </form>
        <p className="mt-6 flex items-center justify-center gap-1.5 text-xs text-slate-500"><ShieldCheck size={14} />登录凭证仅在当前标签页内保存</p>
      </section>
    </main>
  );
}
