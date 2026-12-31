"use client";

import { useEffect, useState } from "react";
import { clearToken, getToken } from "@/lib/auth";
import { verifyToken } from "@/lib/api";
import LoginScreen from "./LoginScreen";

export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  useEffect(() => {
    let active = true;
    const expire = () => setAuthenticated(false);
    window.addEventListener("session-expired", expire);
    const token = getToken();
    if (!token) expire();
    else verifyToken(token).then(() => {
      if (active) setAuthenticated(true);
    }).catch(() => {
      if (active) {
        clearToken();
        expire();
      }
    });
    return () => {
      active = false;
      window.removeEventListener("session-expired", expire);
    };
  }, []);
  if (authenticated === null) return <div className="m-auto text-sm text-slate-500">正在校验登录状态…</div>;
  if (!authenticated) return <LoginScreen onLogin={() => setAuthenticated(true)} />;
  return <>{children}</>;
}
