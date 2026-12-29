"use client";

import { useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";
import ReactMarkdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

export function AssistantMarkdown({ content }: { content: string }) {
  return (
    <div className="min-w-0 break-words font-serif text-body-serif leading-7 text-foreground">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={{
          h1: ({ children }) => (
            <h1 className="mb-3 mt-5 font-sans text-h1 font-semibold first:mt-0">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="mb-2 mt-5 font-sans text-h2 font-semibold first:mt-0">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="mb-2 mt-4 font-sans text-h2 font-semibold">
              {children}
            </h3>
          ),
          p: ({ children }) => <p className="mb-4 last:mb-0">{children}</p>,
          ul: ({ children }) => (
            <ul className="mb-4 list-disc space-y-1 pl-5">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="mb-4 list-decimal space-y-1 pl-5">{children}</ol>
          ),
          blockquote: ({ children }) => (
            <blockquote className="my-4 border-l-2 border-primary pl-4 text-muted-foreground">
              {children}
            </blockquote>
          ),
          a: ({ href, children }) => (
            <a
              href={href}
              target={href?.startsWith("http") ? "_blank" : undefined}
              rel={href?.startsWith("http") ? "noreferrer noopener" : undefined}
              className="font-medium text-info underline decoration-primary underline-offset-4"
            >
              {children}
            </a>
          ),
          code: ({ children }) => (
            <code className="break-words rounded-sm bg-muted px-1 py-0.5 font-mono text-body [overflow-wrap:anywhere]">
              {children}
            </code>
          ),
          pre: ({ children }) => (
            <CodeBlock>{children}</CodeBlock>
          ),
          table: ({ children }) => (
            <div className="my-4 overflow-x-auto">
              <table className="w-full border-collapse font-sans text-body">
                {children}
              </table>
            </div>
          ),
          th: ({ children }) => (
            <th className="border border-border bg-background px-3 py-2 text-left font-semibold">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border border-border px-3 py-2 align-top">
              {children}
            </td>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

function CodeBlock({ children }: { children: ReactNode }) {
  const [copied, setCopied] = useState(false);
  const text =
    typeof children === "object" && children && "props" in (children as object)
      ? String((children as { props?: { children?: unknown } }).props?.children ?? "")
      : String(children ?? "");

  return (
    <div className="group relative my-4 rounded-md bg-code pr-11">
      <button
        type="button"
        className="absolute right-2 top-2 inline-flex size-8 items-center justify-center rounded-md bg-code-foreground/10 text-code-foreground outline-none hover:bg-code-foreground/20 focus-visible:ring-2 focus-visible:ring-ring"
        aria-label={copied ? "Copied" : "Copy code"}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(text);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1500);
          } catch {
            /* ignore */
          }
        }}
      >
        {copied ? (
          <Check
            className={ICON_SIZES.chip}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
        ) : (
          <Copy
            className={ICON_SIZES.chip}
            strokeWidth={ICON_STROKE}
            aria-hidden="true"
          />
        )}
      </button>
      {/* Focusable so keyboard users can scroll long lines. */}
      <pre
        tabIndex={0}
        className="overflow-x-auto py-4 pl-4 pr-2 font-mono text-body text-code-foreground [&_code]:whitespace-pre [&_code]:bg-transparent [&_code]:p-0 [&_code]:[overflow-wrap:normal]">
        {children}
      </pre>
    </div>
  );
}
