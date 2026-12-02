import { useEffect, useEffectEvent, useId, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent } from 'react';
import type { CanvasNode } from '../types/content';
import { activeContent, contentStatuses, type ContentStatus } from '../types/content';
import StudioIcon from './StudioIcon';
import './contentCanvas.css';

const lanes = [
  { kind: 'topics', label: '选题', icon: 'article' },
  { kind: 'article', label: '文章生成与审核', icon: 'article' },
  { kind: 'images', label: '配图结果', icon: 'assets' },
] as const;
const width = 860;
const cardWidth = 230;
const cardHeight = 76;
const top = 49;
const gap = 23;
const maxHeight = 380;
const padding = 16;
const minZoom = .7;
const maxZoom = 1.4;
const arrowOffsets: Record<string, Point> = {
  ArrowLeft: { x: -1, y: 0 },
  ArrowRight: { x: 1, y: 0 },
  ArrowUp: { x: 0, y: -1 },
  ArrowDown: { x: 0, y: 1 },
};

type Point = { x: number; y: number };
type View = Point & { zoom: number };
type Drag = {
  pointerId: number;
  start: Point;
  view: View;
  node?: { id: string; position: Point };
  moved: boolean;
};

function edgePath(from: Point, to: Point) {
  const startY = from.y + cardHeight / 2;
  const endY = to.y + cardHeight / 2;
  if (Math.abs(to.x - from.x) < cardWidth + 10) {
    const startX = from.x + cardWidth;
    const endX = to.x + cardWidth + 5;
    const bendX = Math.max(startX, endX) + 35;
    return `M ${startX} ${startY} C ${bendX} ${startY}, ${bendX} ${endY}, ${endX} ${endY}`;
  }
  const direction = Math.sign(to.x - from.x);
  const startX = from.x + (direction > 0 ? cardWidth : 0);
  const endX = to.x + (direction > 0 ? -5 : cardWidth + 5);
  const bend = Math.max(26, Math.abs(endX - startX) * .58) * direction;
  return `M ${startX} ${startY} C ${startX + bend} ${startY}, ${endX - bend} ${endY}, ${endX} ${endY}`;
}

function nodeStatus(node: CanvasNode) {
  if (node.status === 'approved') return '已通过';
  if (node.status === 'saved') return '已保存';
  if (node.status === 'completed' && node.kind === 'images') return '已保存';
  return contentStatuses[node.status as ContentStatus] ?? node.status;
}

export default function ContentCanvas({ nodes, selected, onSelect }: {
  nodes: CanvasNode[];
  selected?: string;
  onSelect: (node: CanvasNode) => void;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag>(null);
  const suppressClick = useRef(false);
  const marker = useId();
  const [size, setSize] = useState({ width, height: maxHeight });
  const [manualView, setManualView] = useState<View>();
  const [movedNodes, setMovedNodes] = useState<Record<string, Point>>({});
  const [dragging, setDragging] = useState<string>();
  const layout = lanes.map((lane, column) => ({
    ...lane, x: 22 + column * 293,
    items: nodes.filter(node => node.kind === lane.kind),
  }));
  const height = top + Math.max(1, ...layout.map(lane => lane.items.length)) * (cardHeight + gap) - gap + 23;
  const viewportHeight = Math.min(height, maxHeight);
  const positions = new Map(layout.flatMap(lane => lane.items.map((node, row) => [
    node.id, movedNodes[node.id] ?? { x: lane.x, y: top + row * (cardHeight + gap) },
  ] as const)));
  const fitZoom = Math.max(.78, Math.min(1, size.width / width));
  const view = manualView ?? { x: Math.max(0, (size.width - width * fitZoom) / 2), y: 0, zoom: fitZoom };
  const currentZoom = view.zoom;

  useEffect(() => {
    const target = viewport.current;
    if (!target) return;
    const observer = new ResizeObserver(() => setSize({ width: target.clientWidth, height: target.clientHeight }));
    observer.observe(target);
    return () => observer.disconnect();
  }, []);

  function reveal(position: Point) {
    const x = position.x * currentZoom + view.x;
    const y = position.y * currentZoom + view.y;
    const right = x + cardWidth * currentZoom;
    const bottom = y + cardHeight * currentZoom;
    const dx = x < 0 ? padding - x : right > size.width ? size.width - padding - right : 0;
    const dy = y < 0 ? padding - y : bottom > size.height ? size.height - padding - bottom : 0;
    if (dx || dy) setManualView({ ...view, x: view.x + dx, y: view.y + dy });
  }

  const revealSelection = useEffectEvent(() => {
    const position = selected && positions.get(selected);
    if (position && !drag.current) reveal(position);
  });
  useEffect(() => {
    const frame = requestAnimationFrame(() => revealSelection());
    return () => cancelAnimationFrame(frame);
  }, [selected]);

  function fitCanvas() {
    const cards = [...positions.values()];
    const left = Math.min(0, ...cards.map(card => card.x - padding));
    const right = Math.max(width, ...cards.map(card => card.x + cardWidth + padding));
    const upper = Math.min(0, ...cards.map(card => card.y - padding));
    const lower = Math.max(height, ...cards.map(card => card.y + cardHeight + padding));
    const zoom = Math.min(1, size.width / (right - left), size.height / (lower - upper));
    setManualView({
      x: (size.width - (right - left) * zoom) / 2 - left * zoom,
      y: (size.height - (lower - upper) * zoom) / 2 - upper * zoom,
      zoom,
    });
  }

  function zoomCanvas(zoom: number) {
    const ratio = zoom / currentZoom;
    const centerX = size.width / 2;
    const centerY = size.height / 2;
    setManualView({
      x: centerX + (view.x - centerX) * ratio,
      y: centerY + (view.y - centerY) * ratio,
      zoom,
    });
  }

  function startDrag(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !event.isPrimary || drag.current) return;
    const target = event.target as Element;
    const card = target.closest<HTMLButtonElement>('[data-canvas-node]');
    const id = card?.dataset.canvasNode;
    const position = id ? positions.get(id) : undefined;
    suppressClick.current = false;
    drag.current = {
      pointerId: event.pointerId,
      start: { x: event.clientX, y: event.clientY },
      view,
      node: id && position ? { id, position } : undefined,
      moved: false,
    };
    if (event.pointerType === 'mouse') target.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const gesture = drag.current;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    const dx = event.clientX - gesture.start.x;
    const dy = event.clientY - gesture.start.y;
    if (!gesture.moved) {
      if (Math.hypot(dx, dy) < 5) return;
      gesture.moved = true;
      suppressClick.current = true;
      setDragging(gesture.node?.id ?? '');
      if (gesture.node) setManualView(gesture.view);
    }
    if (gesture.node) {
      const { id, position } = gesture.node;
      const { zoom } = gesture.view;
      setMovedNodes(previous => ({
        ...previous,
        [id]: { x: position.x + dx / zoom, y: position.y + dy / zoom },
      }));
    } else {
      setManualView({ ...gesture.view, x: gesture.view.x + dx, y: gesture.view.y + dy });
    }
  }

  function endDrag(event: PointerEvent<HTMLDivElement>) {
    const gesture = drag.current;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    drag.current = null;
    setDragging(undefined);
    if (event.type === 'pointerup' && event.pointerType === 'touch' && gesture.node && !gesture.moved) {
      const node = nodes.find(node => node.id === gesture.node?.id);
      if (node) {
        // Touch selection is handled on release, so swallow a follow-up synthetic click.
        suppressClick.current = true;
        onSelect(node);
      }
    }
  }

  function moveWithKeys(event: KeyboardEvent, id?: string) {
    const offset = arrowOffsets[event.key];
    if (!offset || event.altKey || event.ctrlKey || event.metaKey || drag.current) return;
    event.preventDefault();
    const dx = offset.x * 16;
    const dy = offset.y * 16;
    const position = id ? positions.get(id) : undefined;
    if (id && position) {
      const next = { x: position.x + dx / currentZoom, y: position.y + dy / currentZoom };
      setMovedNodes(previous => ({ ...previous, [id]: next }));
      reveal(next);
    } else {
      setManualView({ ...view, x: view.x + dx, y: view.y + dy });
    }
  }

  return <section className="surface content-canvas" aria-labelledby="content-canvas-title">
    <header className="section-heading">
      <div>
        <h2 id="content-canvas-title">工作流画布</h2>
        <p className="canvas-help muted">拖动空白处平移 · 拖动卡片移动</p>
      </div>
      <div className="canvas-tools" role="group" aria-label="画布缩放">
        <button type="button" className="btn-quiet" onClick={fitCanvas}>适应画布</button>
        <button type="button" className="btn-secondary" aria-label="缩小"
          disabled={currentZoom <= minZoom} onClick={() => zoomCanvas(Math.max(minZoom, currentZoom - .1))}>−</button>
        <span className="tabular muted">{Math.round(currentZoom * 100)}%</span>
        <button type="button" className="btn-secondary" aria-label="放大"
          disabled={currentZoom >= maxZoom} onClick={() => zoomCanvas(Math.min(maxZoom, currentZoom + .1))}>＋</button>
      </div>
    </header>
    <div className="canvas-viewport" ref={viewport} role="group" aria-label="画布"
      aria-description="聚焦画布后用方向键平移，聚焦节点后用方向键移动卡片。"
      tabIndex={0} data-dragging={dragging !== undefined}
      style={{ height: viewportHeight + 2, backgroundPosition: `${view.x}px ${view.y}px`,
        backgroundSize: `${17 * currentZoom}px ${17 * currentZoom}px` }}
      onPointerDown={startDrag} onPointerMove={moveDrag} onPointerUp={endDrag}
      onPointerCancel={endDrag} onLostPointerCapture={endDrag}
      onKeyDown={event => { if (event.target === event.currentTarget) moveWithKeys(event); }}
      onClickCapture={event => {
        if (suppressClick.current && event.detail > 0) {
          suppressClick.current = false;
          event.stopPropagation();
        }
      }}>
        <div className="canvas-board" style={{ width, height, transform: `translate(${view.x}px, ${view.y}px) scale(${currentZoom})` }}>
          <svg className="canvas-edges" width={width} height={height} aria-hidden="true">
            <defs>
              <marker id={marker} markerWidth="10" markerHeight="10" refX="7" refY="5" orient="auto" markerUnits="userSpaceOnUse">
                <path d="M 3 2 L 7 5 L 3 8" fill="none" stroke="context-stroke" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>
            {nodes.map(node => {
              const from = node.parent_id && positions.get(node.parent_id);
              const to = positions.get(node.id);
              if (!from || !to) return null;
              return <path key={node.id} d={edgePath(from, to)} className={selected === node.id || selected === node.parent_id ? 'canvas-edge is-selected' : 'canvas-edge'}
                fill="none" markerEnd={'url(#' + marker + ')'} />;
            })}
          </svg>
          {layout.map(lane => <div key={lane.kind} className="canvas-lane">
            <h3 style={{ left: lane.x }}>{lane.label}</h3>
            {lane.items.map(node => {
              const isSelected = node.id === selected;
              const position = positions.get(node.id)!;
              const tone = node.status === 'approved' || node.status === 'completed' ? 'green'
                : node.status === 'failed' || node.status === 'partial_failed' ? 'red'
                : node.status.endsWith('_pending') ? 'amber'
                : activeContent.has(node.status as ContentStatus) ? 'indigo' : 'neutral';
              return <button key={node.id} type="button" data-canvas-node={node.id}
                data-dragging={node.id === dragging} className="canvas-node"
                style={{ left: position.x, top: position.y, width: cardWidth, height: cardHeight }}
                aria-pressed={isSelected} onClick={() => onSelect(node)}
                onFocus={event => { if (event.currentTarget.matches(':focus-visible')) reveal(position); }}
                onKeyDown={event => moveWithKeys(event, node.id)}>
                <span className="canvas-node-icon"><StudioIcon name={lane.icon} /></span>
                <span className="canvas-node-copy">
                  <span className="canvas-node-title">{node.title}</span>
                  {node.subtitle && <span className="canvas-node-subtitle" title={node.subtitle}>{node.subtitle}</span>}
                </span>
                <span className={'status-pill ' + tone}>{nodeStatus(node)}</span>
              </button>;
            })}
          </div>)}
        </div>
    </div>
  </section>;
}
