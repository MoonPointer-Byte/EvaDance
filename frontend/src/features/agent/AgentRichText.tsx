import { Fragment, ReactNode } from 'react';
import { AgentJobVideo, extractVideoEditJobIds } from './AgentJobVideo';

/**
 * 轻量 Markdown：粗体 / 斜体 / 代码 / 表格 / 参数列表；并内嵌成片播放器。
 */
export function AgentRichText({ text, className }: { text: string; className?: string }) {
  const cleaned = cleanAssistantDisplayText(text || '');
  const jobIds = extractVideoEditJobIds(text || '');
  return (
    <div className={className}>
      {renderBlocks(cleaned)}
      {jobIds.map((id) => (
        <AgentJobVideo key={id} jobId={id} />
      ))}
    </div>
  );
}

/** 去掉会被播放器替代的预览 URL、本机路径等噪音行，压缩多余空行 */
export function cleanAssistantDisplayText(src: string): string {
  return (src || '')
    .replace(/^[^\n]*\/api\/tools\/video-edit\/jobs\/[a-f0-9]{16}\/file[^\n]*$/gim, '')
    .replace(/^[^\n]*成片预览[：:\s]*\/api\/[^\n]*$/gim, '')
    // 本机绝对路径不应出现在对话里（工具结果泄漏 / 模型照抄）
    .replace(/^[^\n]*本地文件[：:][^\n]*$/gim, '')
    .replace(/^[^\n]*(?:\/Volumes\/|\/Users\/|\/home\/|[A-Za-z]:\\)[^\n]*$/gim, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function isTableLine(line: string): boolean {
  const t = line.trim();
  return t.startsWith('|') && t.includes('|', 1);
}

function isTableSep(line: string): boolean {
  return /^\s*\|?\s*:?-{3,}.*\|/.test(line);
}

function parseTableRow(line: string): string[] {
  const t = line.trim().replace(/^\|/, '').replace(/\|$/, '');
  return t.split('|').map((c) => c.trim());
}

function isParamLine(line: string): boolean {
  // - **工程**：`xxx` 或 - 工程：xxx
  return /^\s*[-*]\s+\*?\*?[^：:\n*]+\*?\*?[：:]/.test(line);
}

function isNoiseLabel(label: string): boolean {
  const t = stripMd(label).replace(/\s+/g, '');
  return /^(本地文件|本机路径|文件路径|绝对路径|export_path)$/i.test(t);
}

function humanizeValue(label: string, value: string): string {
  const plain = stripMd(value);
  if (isNoiseLabel(label)) return '';
  // 绝对路径 → 仅文件名
  if (/^(\/Volumes\/|\/Users\/|\/home\/|[A-Za-z]:\\)/.test(plain)) {
    const name = plain.split(/[/\\]/).pop() || plain;
    return name;
  }
  return value;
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
    out.push(...renderFlow(part, `f-${i}`));
  });
  return out;
}

function renderFlow(src: string, keyPrefix: string): ReactNode[] {
  const lines = src.split('\n');
  const out: ReactNode[] = [];
  let i = 0;
  let block = 0;

  while (i < lines.length) {
    // skip blank
    if (!lines[i].trim()) {
      i += 1;
      continue;
    }

    // markdown table
    if (isTableLine(lines[i])) {
      const tableLines: string[] = [];
      while (i < lines.length && (isTableLine(lines[i]) || isTableSep(lines[i]))) {
        tableLines.push(lines[i]);
        i += 1;
      }
      const rows = tableLines.filter((l) => !isTableSep(l)).map(parseTableRow);
      if (rows.length >= 1) {
        const head = rows[0];
        const body = rows.slice(1);
        // 两列表格 → 参数卡
        if (head.length === 2 && body.every((r) => r.length >= 2)) {
          const items = body
            .map((r) => ({ label: r[0], value: humanizeValue(r[0], r[1] || '') }))
            .filter((it) => it.value && !isNoiseLabel(it.label));
          if (items.length) {
            out.push(
              <dl key={`${keyPrefix}-kv-${block++}`} className="agent-md__kv">
                {items.map((it, ri) => (
                  <div key={ri} className="agent-md__kv-row">
                    <dt>{stripMd(it.label)}</dt>
                    <dd>{renderInline(it.value)}</dd>
                  </div>
                ))}
              </dl>
            );
          }
        } else {
          out.push(
            <div key={`${keyPrefix}-tbl-${block++}`} className="agent-md__table-wrap">
              <table className="agent-md__table">
                <thead>
                  <tr>
                    {head.map((c, ci) => (
                      <th key={ci}>{stripMd(c)}</th>
                    ))}
                  </tr>
                </thead>
                {body.length > 0 && (
                  <tbody>
                    {body.map((r, ri) => (
                      <tr key={ri}>
                        {head.map((_, ci) => (
                          <td key={ci}>{renderInline(r[ci] || '')}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                )}
              </table>
            </div>
          );
        }
      }
      continue;
    }

    // bullet param list → kv card
    if (isParamLine(lines[i])) {
      const items: Array<{ label: string; value: string }> = [];
      while (i < lines.length && isParamLine(lines[i])) {
        const m = lines[i].match(/^\s*[-*]\s+\*?\*?([^：:*]+)\*?\*?[：:]\s*(.*)$/);
        if (m) {
          const label = m[1].trim();
          const value = humanizeValue(label, m[2].trim());
          if (value && !isNoiseLabel(label)) items.push({ label, value });
        }
        i += 1;
      }
      if (items.length) {
        out.push(
          <dl key={`${keyPrefix}-pl-${block++}`} className="agent-md__kv">
            {items.map((it, ii) => (
              <div key={ii} className="agent-md__kv-row">
                <dt>{it.label}</dt>
                <dd>{renderInline(it.value)}</dd>
              </div>
            ))}
          </dl>
        );
      }
      continue;
    }

    // paragraph until blank / table / param list
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !isTableLine(lines[i]) &&
      !isParamLine(lines[i])
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    // heading-ish **title** alone
    if (paraLines.length === 1 && /^\*\*[^*]+\*\*\s*$/.test(paraLines[0].trim())) {
      out.push(
        <div key={`${keyPrefix}-h-${block++}`} className="agent-md__heading">
          {stripMd(paraLines[0])}
        </div>
      );
    } else {
      out.push(
        <p key={`${keyPrefix}-p-${block++}`} className="agent-md__p">
          {paraLines.map((line, k) => (
            <Fragment key={k}>
              {k > 0 ? <br /> : null}
              {renderInline(line)}
            </Fragment>
          ))}
        </p>
      );
    }
  }
  return out;
}

function stripMd(s: string): string {
  return s.replace(/\*\*/g, '').replace(/`/g, '').trim();
}

function renderInline(line: string): ReactNode[] {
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
      const code = raw.slice(1, -1);
      // 长 id 缩短展示
      const short =
        /^[a-f0-9]{16}$/i.test(code) ? `${code.slice(0, 6)}…${code.slice(-4)}` : code;
      nodes.push(
        <code key={`c-${idx++}`} className="agent-md__code" title={code}>
          {short}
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
