import { contentStatuses, type CanvasNode } from '../types/content';

export default function ContentStatus({ status }: { status: CanvasNode['status'] }) {
  const tone = status.endsWith('_pending') ? 'amber' : status === 'completed' || status === 'approved' ? 'green'
    : status.includes('failed') ? 'red' : ['cancelled', 'pending', 'saved'].includes(status) ? 'neutral' : 'indigo';
  const label = status === 'approved' ? '审核通过' : status === 'saved' ? '已保存' : contentStatuses[status] ?? status;
  return <span className={'status-pill ' + tone}><i aria-hidden="true" />{label}</span>;
}
