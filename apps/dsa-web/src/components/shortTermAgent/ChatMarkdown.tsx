import React from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { cn } from '../../utils/cn';

interface ChatMarkdownProps {
  content: string;
  className?: string;
}

const markdownComponents: Components = {
  table: ({ children }) => (
    <div className="st-table-scroll">
      <table>{children}</table>
    </div>
  ),
  th: ({ children }) => <th>{children}</th>,
  td: ({ children }) => <td>{children}</td>,
};

/** 短线助手消息 Markdown（表格横向滚动、章节间距、引用块） */
export const ChatMarkdown: React.FC<ChatMarkdownProps> = ({
  content,
  className,
}) => (
  <div
    className={cn(
      'st-agent-prose chat-prose prose prose-invert max-w-none',
      className,
    )}
  >
    <Markdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
      {content}
    </Markdown>
  </div>
);
