import type { CSSProperties } from 'react';

export default function ProgressIndicator({ label, value }: { label: string; value?: number }) {
  const percent = value === undefined ? undefined : Math.max(0, Math.min(100, value));
  return <div className="progress-track" role="progressbar" aria-label={label} aria-valuenow={percent}
    data-indeterminate={percent === undefined}>
    <div className="progress-fill" style={{ '--progress': (percent ?? 0) / 100 } as CSSProperties} />
  </div>;
}
