import StudioIcon from './StudioIcon';

export function LoadingSkeleton({ label, variant = 'panel' }: { label: string; variant?: 'panel' | 'table' | 'list' }) {
  return <div className={'loading-skeleton skeleton-' + variant} role="status">
    <span className="sr-only">{label}</span>
    <div className="skeleton-content" aria-hidden="true">
      <i /><i /><i />
    </div>
  </div>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return <div className="empty-state async-error">
    <p role="alert">{message}</p>
    <button className="btn-secondary" type="button" onClick={onRetry}>重新加载</button>
  </div>;
}

export function EmptyState({ icon, title, description, children }: {
  icon: 'video' | 'article' | 'assets';
  title: string;
  description?: string;
  children?: React.ReactNode;
}) {
  return <div className="empty-state">
    <StudioIcon name={icon} /><h3>{title}</h3>
    {description && <p>{description}</p>}
    {children}
  </div>;
}
