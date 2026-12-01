import { useEffect, useRef, useState } from 'react';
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
  const selectedCard = useRef<HTMLButtonElement>(null);
  const [fit, setFit] = useState(1);
  const [zoom, setZoom] = useState<number>();
  const marker = 'content-canvas-arrow';
  const currentZoom = zoom ?? fit;
  const layout = lanes.map((lane, column) => ({
    ...lane, x: 22 + column * 293,
    items: nodes.filter(node => node.kind === lane.kind),
  }));
  const height = top + Math.max(1, ...layout.map(lane => lane.items.length)) * (cardHeight + gap) - gap + 23;
  const positions = new Map(layout.flatMap(lane => lane.items.map((node, row) => [
    node.id, { x: lane.x, y: top + row * (cardHeight + gap), node },
  ] as const)));

  useEffect(() => {
    const target = viewport.current;
    if (!target) return;
    const observer = new ResizeObserver(() => setFit(Math.max(.78, Math.min(1, target.clientWidth / width))));
    observer.observe(target);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const area = viewport.current;
    const button = selectedCard.current;
    if (!area || !button) return;
    const visible = area.getBoundingClientRect();
    const box = button.getBoundingClientRect();
    if (box.top < visible.top || box.bottom > visible.bottom) {
      area.scrollTop += box.top - visible.top - 16;
    }
    if (box.left < visible.left || box.right > visible.right) {
      area.scrollLeft += box.left - visible.left - 16;
    }
  }, [selected]);

  return <section className="surface content-canvas" aria-labelledby="content-canvas-title">
    <header className="section-heading">
      <h2 id="content-canvas-title">工作流画布</h2>
      <div className="canvas-tools" role="group" aria-label="画布缩放">
        <button type="button" className="btn-quiet" onClick={() => setZoom(undefined)}>适应画布</button>
        <button type="button" className="btn-secondary" aria-label="缩小"
          disabled={currentZoom <= .7} onClick={() => setZoom(Math.max(.7, currentZoom - .1))}>−</button>
        <span className="tabular muted">{Math.round(currentZoom * 100)}%</span>
        <button type="button" className="btn-secondary" aria-label="放大"
          disabled={currentZoom >= 1.4} onClick={() => setZoom(Math.min(1.4, currentZoom + .1))}>＋</button>
      </div>
    </header>
    <div className="canvas-viewport" ref={viewport}>
      <div className="canvas-scale" style={{ width: width * currentZoom, height: height * currentZoom }}>
        <div className="canvas-board" style={{ width, height, transform: 'scale(' + currentZoom + ')' }}>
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
              const startX = from.x + cardWidth;
              const endX = to.x - 5;
              const startY = from.y + cardHeight / 2;
              const endY = to.y + cardHeight / 2;
              const bend = Math.max(26, (endX - startX) * .58);
              const sameLane = from.x === to.x;
              const path = sameLane
                ? `M ${startX} ${startY} C ${startX + 40} ${startY}, ${startX + 40} ${endY}, ${startX + 5} ${endY}`
                : `M ${startX} ${startY} C ${startX + bend} ${startY}, ${endX - bend} ${endY}, ${endX} ${endY}`;
              return <path key={node.id} d={path} className={selected === node.id || selected === node.parent_id ? 'canvas-edge is-selected' : 'canvas-edge'}
                fill="none" markerEnd={'url(#' + marker + ')'} />;
            })}
          </svg>
          {layout.map(lane => <div key={lane.kind} className="canvas-lane" style={{ left: lane.x }}>
            <h3>{lane.label}</h3>
            {lane.items.map((node, row) => {
              const isSelected = node.id === selected;
              const tone = node.status === 'approved' || node.status === 'completed' ? 'green'
                : node.status === 'failed' || node.status === 'partial_failed' ? 'red'
                : node.status.endsWith('_pending') ? 'amber'
                : activeContent.has(node.status as ContentStatus) ? 'indigo' : 'neutral';
              return <button key={node.id} type="button" ref={isSelected ? selectedCard : undefined}
                className="canvas-node" style={{ top: top + row * (cardHeight + gap), width: cardWidth, height: cardHeight }}
                aria-pressed={isSelected} onClick={() => onSelect(node)}>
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
    </div>
  </section>;
}
