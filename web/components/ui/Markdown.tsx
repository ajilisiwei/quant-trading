"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { cn } from "@/lib/cn";

/**
 * 终端风格的 Markdown 渲染器 —— 用于 AI 问股回答 / 策略 explanation.
 *
 * 设计：
 * - 没用 ``@tailwindcss/typography``（``prose``），手动给每个标签上类
 *   以保持 design-system 的紧凑数据密度风格
 * - 行内代码 / 代码块走 mono 字体 + bg-base 边框
 * - 链接默认 ``target=_blank`` + ``rel=noreferrer``
 * - 数学 / HTML / raw HTML 全部不渲染（remarkGfm 不开 raw HTML）
 */
export function Markdown({
  children,
  className,
}: {
  children: string;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "text-[13px] leading-relaxed text-ink-primary",
        "[&_p]:my-1.5 [&_p:first-child]:mt-0 [&_p:last-child]:mb-0",
        "[&_strong]:font-medium [&_strong]:text-ink-primary",
        "[&_em]:italic [&_em]:text-ink-secondary",
        "[&_h1]:text-[15px] [&_h1]:font-medium [&_h1]:text-ink-primary [&_h1]:mt-3 [&_h1]:mb-1.5",
        "[&_h2]:text-[14px] [&_h2]:font-medium [&_h2]:text-ink-primary [&_h2]:mt-2.5 [&_h2]:mb-1",
        "[&_h3]:text-[13px] [&_h3]:font-medium [&_h3]:text-ink-primary [&_h3]:mt-2 [&_h3]:mb-1",
        "[&_h4]:text-[12.5px] [&_h4]:font-medium [&_h4]:text-ink-secondary [&_h4]:mt-1.5 [&_h4]:mb-1",
        "[&_ul]:list-disc [&_ul]:pl-5 [&_ul]:my-1.5",
        "[&_ol]:list-decimal [&_ol]:pl-5 [&_ol]:my-1.5",
        "[&_li]:my-0.5",
        "[&_a]:text-accent [&_a]:underline [&_a]:underline-offset-2 hover:[&_a]:text-accent-hover",
        "[&_blockquote]:border-l-2 [&_blockquote]:border-accent [&_blockquote]:pl-3 [&_blockquote]:my-2 [&_blockquote]:text-ink-secondary",
        "[&_hr]:my-3 [&_hr]:border-line-subtle",
        // 行内 code
        "[&_:not(pre)>code]:px-1 [&_:not(pre)>code]:py-0.5 [&_:not(pre)>code]:bg-base [&_:not(pre)>code]:border [&_:not(pre)>code]:border-line-subtle",
        "[&_:not(pre)>code]:mono [&_:not(pre)>code]:text-[11.5px]",
        // 代码块
        "[&_pre]:my-2 [&_pre]:p-3 [&_pre]:bg-base [&_pre]:border [&_pre]:border-line-subtle [&_pre]:overflow-x-auto",
        "[&_pre>code]:mono [&_pre>code]:text-[11.5px] [&_pre>code]:leading-relaxed [&_pre>code]:bg-transparent [&_pre>code]:border-0 [&_pre>code]:p-0",
        // 表格
        "[&_table]:my-2 [&_table]:w-full [&_table]:border [&_table]:border-line-subtle",
        "[&_th]:bg-base [&_th]:text-left [&_th]:px-2 [&_th]:py-1.5 [&_th]:label-caps [&_th]:border-b [&_th]:border-line-subtle",
        "[&_td]:px-2 [&_td]:py-1.5 [&_td]:border-b [&_td]:border-line-subtle/60 [&_td]:text-[12px]",
        className,
      )}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children: linkChildren, ...rest }) => (
            <a href={href} target="_blank" rel="noreferrer" {...rest}>
              {linkChildren}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
