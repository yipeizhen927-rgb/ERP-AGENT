"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkBreaks from "remark-breaks";
import { FileLink, FileImage } from "./Download";
import { downloadName } from "@/lib/api";
import { normalizeMarkdown } from "@/lib/markdown";

interface Props {
  content: string;
  streaming?: boolean;
}

export default function MarkdownContent({ content, streaming = false }: Props) {
  if (!content.trim()) {
    if (!streaming) return null;
    return (
      <div className="flex items-center gap-1.5 py-1">
        <span className="typing-dot w-2 h-2 bg-blue-500 rounded-full inline-block animate-bounce [animation-delay:0ms]" />
        <span className="typing-dot w-2 h-2 bg-blue-500 rounded-full inline-block animate-bounce [animation-delay:150ms]" />
        <span className="typing-dot w-2 h-2 bg-blue-500 rounded-full inline-block animate-bounce [animation-delay:300ms]" />
      </div>
    );
  }

  const rendered = normalizeMarkdown(content);

  return (
    <div className="text-sm markdown-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkBreaks]}
        components={{
          a: ({ href, children }) => {
            const name = downloadName(href);
            if (name) return <FileLink name={name}>{children}</FileLink>;
            return <a href={href} target="_blank" rel="noreferrer" className="text-blue-600 underline break-all">{children}</a>;
          },
          img: ({ src, alt }) => {
            const name = typeof src === "string" ? downloadName(src) : null;
            return name ? <FileImage key={name} name={name} alt={alt || name} /> : <span>{alt}</span>;
          },
          table: ({ node: _node, ...props }) => (
            <div className="my-3 overflow-x-auto">
              <table {...props} />
            </div>
          ),
        }}
      >
        {rendered}
      </ReactMarkdown>
      {streaming && <span className="streaming-cursor" aria-hidden="true" />}
    </div>
  );
}
