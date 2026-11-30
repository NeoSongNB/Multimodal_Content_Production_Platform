import { contentStatuses, type ContentStatus } from '../types/content';

export default function ContentStatus({ status }: { status: ContentStatus }) {
  const tone = status.endsWith('_pending') ? 'amber' : status === 'completed' ? 'green'
    : status.includes('failed') ? 'red' : status === 'cancelled' ? 'neutral' : 'indigo';
  return <span className={'status-pill ' + tone}><i />{contentStatuses[status] ?? status}</span>;
}
