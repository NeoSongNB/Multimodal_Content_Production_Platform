import { useEffect, useId, useRef, useState } from 'react';

export default function ContentImagePlan({ sourceTitle, busy, onClose, onSubmit }: {
  sourceTitle: string;
  busy: boolean;
  onClose: () => void;
  onSubmit: (count: number) => void;
}) {
  const form = useRef<HTMLFormElement>(null);
  const titleId = useId();
  const [count, setCount] = useState(1);

  useEffect(() => {
    form.current?.focus();
  }, []);

  return <form ref={form} tabIndex={-1} aria-labelledby={titleId} className="image-plan-form form-stack panel-enter" onSubmit={event => {
    event.preventDefault();
    if (!busy) onSubmit(count);
  }}>
    <h3 id={titleId}>{sourceTitle} · 新建配图方案</h3>
    <label className="image-plan-count">配图数量
      <select value={count} disabled={busy} onChange={event => setCount(Number(event.target.value))}>
        <option value={1}>1 张</option>
        <option value={2}>2 张</option>
      </select>
    </label>
    <p className="muted">本步调用一次文本模型提炼视觉方案，可能消耗额度。审核后可逐个选择生图。</p>
    <div className="button-row">
      <button type="button" className="btn-secondary" disabled={busy} onClick={onClose}>取消</button>
      <button type="submit" className="btn-primary" disabled={busy}>{busy ? '正在提交…' : '提炼视觉方案'}</button>
    </div>
  </form>;
}
