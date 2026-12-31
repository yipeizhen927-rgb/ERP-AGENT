"use client";

import { useEffect, useState, type ReactNode } from "react";
import { download } from "@/lib/api";

export function FileLink({ name, children }: { name: string; children: ReactNode }) {
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      const url = URL.createObjectURL(await download(name));
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = name;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return <button className="text-blue-700 underline" onClick={save} disabled={busy}>
    {busy ? "正在下载…" : failed ? "下载失败，点击重试" : children}
  </button>;
}

export function FileImage({ name, alt }: { name: string; alt: string }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let objectURL = "";
    download(name, controller.signal).then((blob) => {
      if (!controller.signal.aborted && /^image\/(png|jpeg|gif|webp)$/.test(blob.type)) {
        objectURL = URL.createObjectURL(blob);
        setUrl(objectURL);
      }
    }).catch(() => setUrl(""));
    return () => {
      controller.abort();
      if (objectURL) URL.revokeObjectURL(objectURL);
    };
  }, [name]);
  return url
    ? <img src={url} alt={alt} className="my-3 max-w-full rounded-lg border border-gray-200" />
    : <FileLink name={name}>{alt}</FileLink>;
}
