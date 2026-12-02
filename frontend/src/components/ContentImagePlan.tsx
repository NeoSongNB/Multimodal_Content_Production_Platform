import { useEffect, useId, useRef, useState } from 'react';
import { contentCanvasApi } from '../services/contentApi';
import { apiMessage } from '../services/api';
import type { ReusableImage } from '../types/content';

export default function ContentImagePlan({ workflowId, sourceTitle, defaultCount, initialSlots, busy, onClose, onSave }: {
  workflowId: string;
  sourceTitle: string;
  defaultCount: number;
  initialSlots?: (string | null)[];
  busy: boolean;
  onClose: () => void;
  onSave: (slots: (string | null)[]) => void;
}) {
  const form = useRef<HTMLFormElement>(null);
  const titleId = useId();
  const [available, setAvailable] = useState<ReusableImage[]>([]);
  const [slots, setSlots] = useState(() =>
    (initialSlots ?? []).map(asset => ({ key: crypto.randomUUID(), asset })));
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const newCount = slots.filter(slot => slot.asset === null).length;
  const nextReusable = available.find(image => !slots.some(slot => slot.asset === image.id));
  const hasUnavailable = loaded && slots.some(slot => slot.asset !== null && !available.some(image => image.id === slot.asset));
  const appendBlank = (count: number) => setSlots(current => [
    ...current, ...Array.from({ length: Math.min(count, 6 - current.length) },
      () => ({ key: crypto.randomUUID(), asset: null })),
  ]);

  useEffect(() => {
    form.current?.focus();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void contentCanvasApi.reusable(workflowId, controller.signal).then(items => {
      if (!controller.signal.aborted) {
        setAvailable(items);
        setLoaded(true);
      }
    }).catch(problem => {
      if (!controller.signal.aborted) setError(apiMessage(problem, '无法加载可沿用的图片。'));
    });
    return () => controller.abort();
  }, [workflowId]);

  return <form ref={form} tabIndex={-1} aria-labelledby={titleId} className="image-plan-form form-stack" onSubmit={event => {
    event.preventDefault();
    onSave(slots.map(slot => slot.asset));
  }}>
    <h3 id={titleId}>{sourceTitle} · 新建配图方案</h3>
    {error && <p className="form-error" role="alert">{error}</p>}
    {slots.map((slot, index) =>
      <div className="image-plan-slot" key={slot.key}>
        <label>位置 {index + 1}
          <select value={slot.asset ?? ''} disabled={busy || (!loaded && !!slot.asset)} onChange={event => {
            const asset = event.target.value || null;
            setSlots(previous => previous.map(item => item.key === slot.key ? { ...item, asset } : item));
          }}>
            <option value="">生成新图</option>
            {slot.asset && !available.some(image => image.id === slot.asset) &&
              <option value={slot.asset}>{loaded ? '素材已不可用' : '正在读取原图…'}</option>}
            {available.map(image => <option value={image.id} key={image.id}
              disabled={slots.some(item => item.asset === image.id && item.key !== slot.key)}>
              {'沿用 · ' + image.title + '（位置 ' + (image.index + 1) + '）'}
            </option>)}
          </select>
        </label>
        <button type="button" className="btn-secondary" disabled={busy} onClick={() => setSlots(current =>
          current.filter(item => item.key !== slot.key))}>移除<span className="sr-only">位置 {index + 1}</span></button>
      </div>)}
    <div className="button-row">
      {available.length > 0 && <button type="button" className="btn-secondary"
        disabled={busy || slots.length >= 6 || !nextReusable} onClick={() => {
          if (nextReusable) setSlots(current => [...current, { key: crypto.randomUUID(), asset: nextReusable.id }]);
        }}>沿用已有配图</button>}
      <button type="button" className="btn-secondary" disabled={busy || slots.length >= 6}
        onClick={() => appendBlank(1)}>添加新图位置</button>
      {!slots.length && <button type="button" className="btn-quiet" disabled={busy}
        onClick={() => appendBlank(defaultCount)}>添加默认 {defaultCount} 张</button>}
    </div>
    <p className="muted" role="status">{newCount > 0
      ? `将提取 1 次配图描述，并生成 ${newCount} 张新图。可能扣除模型额度或产生费用。`
      : slots.length ? '只引用已归档素材，不调用模型。' : '当前方案无配图，不调用模型。'}</p>
    <div className="button-row">
      <button type="button" className="btn-secondary" disabled={busy} onClick={onClose}>取消</button>
      <button type="submit" className="btn-primary" disabled={busy || hasUnavailable || (!loaded && newCount < slots.length)}>
        {newCount ? '生成新图并保存方案' : '保存配图方案'}
      </button>
    </div>
  </form>;
}
