import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

export default function PageTransition({ children }: { children: ReactNode }) {
  const { pathname, key, hash } = useLocation();
  const navigation = useNavigationType();
  const scrollPositions = useRef(new Map<string, number>());
  const region = useRef<HTMLDivElement>(null);
  const previous = useRef<{ pathname: string; key: string }>(null);

  useLayoutEffect(() => {
    const original = history.scrollRestoration;
    history.scrollRestoration = 'manual';
    return () => { history.scrollRestoration = original; };
  }, []);

  useLayoutEffect(() => {
    const positions = scrollPositions.current;
    const prior = previous.current;
    const sameAssets = prior?.pathname.startsWith('/assets') && pathname.startsWith('/assets');
    const changedPage = !!prior && prior.pathname !== pathname && !sameAssets;
    let target = changedPage && !hash ? (navigation === 'POP' ? positions.get(key) ?? 0 : 0) : undefined;
    let resize: ResizeObserver | undefined;
    function stopRestore() {
      target = undefined;
      resize?.disconnect();
    }
    function restore() {
      if (target === undefined) return;
      window.scrollTo(0, target);
      if (Math.abs(window.scrollY - target) < 2) stopRestore();
    }
    restore();
    if (target !== undefined && region.current) {
      resize = new ResizeObserver(restore);
      resize.observe(region.current);
    }
    previous.current = { pathname, key };

    function recordScroll() {
      if (target === undefined) positions.set(key, window.scrollY);
    }
    recordScroll();
    window.addEventListener('scroll', recordScroll, { passive: true });
    window.addEventListener('wheel', stopRestore, { passive: true });
    window.addEventListener('pointerdown', stopRestore, { passive: true });
    window.addEventListener('keydown', stopRestore);
    if (positions.size > 60) {
      const oldest = positions.keys().next().value;
      if (oldest !== undefined) positions.delete(oldest);
    }
    return () => {
      stopRestore();
      window.removeEventListener('scroll', recordScroll);
      window.removeEventListener('wheel', stopRestore);
      window.removeEventListener('pointerdown', stopRestore);
      window.removeEventListener('keydown', stopRestore);
    };
  }, [pathname, key, hash, navigation]);

  const surface = pathname.startsWith('/assets') ? '/assets' : pathname;
  return <div ref={region} className="page-enter" key={surface}>{children}</div>;
}
