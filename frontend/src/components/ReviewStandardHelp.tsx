import { useEffect, useId, useRef, useState } from 'react';
import './review-standard-help.css';

/** Contextual help; never changes the selected moderation policy. */
export default function ReviewStandardHelp() {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    const onOutside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', onOutside);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onOutside);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <span className="review-standard-help" ref={root}>
      <button
        type="button"
        className="review-standard-help__button"
        aria-label="查看审核标准说明"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
      >?</button>
      {open && (
        <span className="review-standard-help__popup" id={panelId} role="dialog" aria-label="审核标准说明">
          <strong>审核标准说明</strong>
          <span>通用、宽松、严格：使用不同的风险判定阈值。</span>
          <span>Meta 投放：针对 Meta 广告投放场景。</span>
          <span>YouTube 频道：用于上传 YouTube 频道前的内容风险预检，不是广告投放规则，也不保证平台审核通过。</span>
          <small>点击空白处或按 Esc 关闭</small>
        </span>
      )}
    </span>
  );
}
