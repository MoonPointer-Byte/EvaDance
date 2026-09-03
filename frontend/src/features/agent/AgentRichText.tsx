import { Fragment, ReactNode } from 'react';

/**
 * 轻量 Markdown 渲染：粗体 / 斜体 / 行内代码 / 代码块 / 换行。
 * 不使用 dangerouslySetInnerHTML，避免 XSS。
 */
export function AgentRichText({ text, className }: { text: string; className?: string }) {
  return <div className={className}>{renderBlocks(text || '')}</div>;
}

function renderBlocks(src: string): ReactNode[] {
  const parts = src.split(/(```[\s\S]*?```)/g);
  const out: ReactNode[] = [];
  parts.forEach((part, i) => {
    if (!part) return;
    if (part.startsWith('```') && part.endsWith('```')) {
      const inner = part.slice(3, -3).replace(/^\w*\n/, '');
      out.push(
        <pre key={`c-${i}`} className="agent-md__pre">
          <code>{inner.trimEnd()}</code>
        </pre>
      );
      return;
    }
    const paras = part.split(/\n{2,}/);
    paras.forEach((para, j) => {
      const lines = para.split('\n');
      out.push(
        <p key={`p-${i}-${j}`} className="agent-md__p">
          {lines.map((line, k) => (
            <Fragment key={`l-${i}-${j}-${k}`}>
              {k > 0 ? <br /> : null}
              {renderInline(line)}
            </Fragment>
          ))}
        </p>
      );
    });
  });
  return out;
}

function renderInline(line: string): ReactNode[] {
  // **bold** · *italic* · `code` · ~~strike~~
  const token =
    /(\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|`[^`\n]+?`|~~[^~\n]+?~~)/g;
  const nodes: ReactNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  let idx = 0;
  while ((m = token.exec(line)) !== null) {
    if (m.index > last) nodes.push(line.slice(last, m.index));
    const raw = m[0];
    if (raw.startsWith('**') && raw.endsWith('**')) {
      nodes.push(
        <strong key={`b-${idx++}`} className="agent-md__strong">
          {raw.slice(2, -2)}
        </strong>
      );
    } else if (raw.startsWith('~~') && raw.endsWith('~~')) {
      nodes.push(
        <del key={`d-${idx++}`} className="agent-md__del">
          {raw.slice(2, -2)}
        </del>
      );
    } else if (raw.startsWith('`') && raw.endsWith('`')) {
      nodes.push(
        <code key={`c-${idx++}`} className="agent-md__code">
          {raw.slice(1, -1)}
        </code>
      );
    } else if (raw.startsWith('*') && raw.endsWith('*')) {
      nodes.push(
        <em key={`i-${idx++}`} className="agent-md__em">
          {raw.slice(1, -1)}
        </em>
      );
    } else {
      nodes.push(raw);
    }
    last = m.index + raw.length;
  }
  if (last < line.length) nodes.push(line.slice(last));
  return nodes;
}
