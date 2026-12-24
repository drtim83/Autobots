import { useMemo, useRef, useState } from 'react';
import { ZoomIn, ZoomOut, RotateCcw, LayoutGrid, X } from 'lucide-react';
import type { Bot, DagEdge, DagNode, DagNodeType } from '../types';

export interface NodeRunStatus {
  status: string;
  model_used?: string;
  task_id?: string;
}

interface DagCanvasProps {
  nodes: DagNode[];
  edges: DagEdge[];
  bots: Bot[];
  editable?: boolean;
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string | null) => void;
  onNodesChange?: (nodes: DagNode[]) => void;
  onEdgesChange?: (edges: DagEdge[]) => void;
  taskStatusByNodeId?: Record<string, NodeRunStatus>;
  onAutoLayout?: () => void;
  heightClass?: string;
}

const NODE_W = 224;
const NODE_H = 104;

const TYPE_STYLES: Record<DagNodeType, { accent: string; pill: string; label: string }> = {
  trigger: {
    accent: 'border-l-amber-400',
    pill: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    label: 'TRIGGER',
  },
  agent: {
    accent: 'border-l-indigo-400',
    pill: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
    label: 'AGENT',
  },
  tool: {
    accent: 'border-l-cyan-400',
    pill: 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40',
    label: 'TOOL',
  },
  condition: {
    accent: 'border-l-violet-400',
    pill: 'bg-violet-500/20 text-violet-300 border-violet-500/40',
    label: 'IF',
  },
  merge: {
    accent: 'border-l-emerald-400',
    pill: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    label: 'MERGE',
  },
};

const STATUS_BADGE: Record<string, string> = {
  pending: 'bg-slate-800 text-slate-300 border-slate-700',
  running: 'bg-amber-500/20 text-amber-300 border-amber-400/50 animate-pulse',
  completed: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/50',
  failed: 'bg-rose-500/20 text-rose-300 border-rose-500/50',
  skipped: 'bg-slate-800/80 text-slate-400 border-slate-700',
  stopped: 'bg-orange-500/20 text-orange-300 border-orange-500/50',
};

const STATUS_BORDER: Record<string, string> = {
  running: 'border-amber-400/80 shadow-[0_0_16px_rgba(251,191,36,0.2)]',
  completed: 'border-emerald-500/70',
  failed: 'border-rose-500/80',
  skipped: 'border-slate-700/60 opacity-65',
  stopped: 'border-orange-500/70',
};

function getOutputPort(node: DagNode, condition?: '' | 'true' | 'false') {
  const x = node.position.x + NODE_W;
  if (node.type === 'condition') {
    return {
      x,
      y: node.position.y + (condition === 'false' ? NODE_H * 0.72 : NODE_H * 0.34),
    };
  }
  return { x, y: node.position.y + NODE_H * 0.52 };
}

function getInputPort(node: DagNode) {
  return { x: node.position.x, y: node.position.y + NODE_H * 0.52 };
}

function bezierPath(x1: number, y1: number, x2: number, y2: number): string {
  const dx = Math.max(60, Math.abs(x2 - x1) * 0.45);
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

export function DagCanvas({
  nodes,
  edges,
  bots,
  editable = false,
  selectedNodeId = null,
  onSelectNode,
  onNodesChange,
  onEdgesChange,
  taskStatusByNodeId,
  onAutoLayout,
  heightClass = 'h-[540px]',
}: DagCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [zoom, setZoom] = useState(0.95);
  const [pan, setPan] = useState({ x: 24, y: 24 });
  const [dragNode, setDragNode] = useState<{
    id: string;
    startClientX: number;
    startClientY: number;
    origX: number;
    origY: number;
  } | null>(null);
  const [dragPan, setDragPan] = useState<{
    startClientX: number;
    startClientY: number;
    origX: number;
    origY: number;
  } | null>(null);
  const [connectFrom, setConnectFrom] = useState<{
    sourceId: string;
    condition: '' | 'true' | 'false';
  } | null>(null);
  const [pointerWorld, setPointerWorld] = useState<{ x: number; y: number } | null>(null);
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null);

  const botMap = useMemo(() => {
    const m: Record<string, Bot> = {};
    for (const b of bots) m[b.id] = b;
    return m;
  }, [bots]);

  const nodeMap = useMemo(() => {
    const m: Record<string, DagNode> = {};
    for (const n of nodes) m[n.id] = n;
    return m;
  }, [nodes]);

  const clientToWorld = (clientX: number, clientY: number) => {
    const rect = containerRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: (clientX - rect.left - pan.x) / zoom,
      y: (clientY - rect.top - pan.y) / zoom,
    };
  };

  const handleBgPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget && !(e.target as HTMLElement).dataset.dagBg) return;
    if (connectFrom) {
      setConnectFrom(null);
      setPointerWorld(null);
      return;
    }
    onSelectNode?.(null);
    setDragPan({
      startClientX: e.clientX,
      startClientY: e.clientY,
      origX: pan.x,
      origY: pan.y,
    });
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (dragNode && onNodesChange) {
      const dx = (e.clientX - dragNode.startClientX) / zoom;
      const dy = (e.clientY - dragNode.startClientY) / zoom;
      onNodesChange(
        nodes.map((n) =>
          n.id === dragNode.id
            ? {
                ...n,
                position: {
                  x: Math.max(0, Math.round(dragNode.origX + dx)),
                  y: Math.max(0, Math.round(dragNode.origY + dy)),
                },
              }
            : n,
        ),
      );
      return;
    }
    if (dragPan) {
      setPan({
        x: dragPan.origX + (e.clientX - dragPan.startClientX),
        y: dragPan.origY + (e.clientY - dragPan.startClientY),
      });
      return;
    }
    if (connectFrom) {
      setPointerWorld(clientToWorld(e.clientX, e.clientY));
    }
  };

  const handlePointerUp = () => {
    setDragNode(null);
    setDragPan(null);
  };

  const startConnection = (
    e: React.MouseEvent,
    sourceId: string,
    condition: '' | 'true' | 'false',
  ) => {
    e.stopPropagation();
    if (!editable) return;
    if (connectFrom && connectFrom.sourceId === sourceId && connectFrom.condition === condition) {
      setConnectFrom(null);
      setPointerWorld(null);
      return;
    }
    setConnectFrom({ sourceId, condition });
    setPointerWorld(clientToWorld(e.clientX, e.clientY));
  };

  const finishConnection = (e: React.MouseEvent, targetId: string) => {
    e.stopPropagation();
    if (!editable || !connectFrom || !onEdgesChange) return;
    if (connectFrom.sourceId === targetId) {
      setConnectFrom(null);
      setPointerWorld(null);
      return;
    }
    const exists = edges.some(
      (ed) =>
        ed.source === connectFrom.sourceId &&
        ed.target === targetId &&
        (ed.condition || '') === connectFrom.condition,
    );
    if (!exists) {
      const id = `edge_${Date.now()}_${connectFrom.sourceId}_${targetId}`;
      const newEdge: DagEdge = {
        id,
        source: connectFrom.sourceId,
        target: targetId,
        condition: connectFrom.condition,
        label: connectFrom.condition ? connectFrom.condition.toUpperCase() : '',
      };
      onEdgesChange([...edges, newEdge]);
    }
    setConnectFrom(null);
    setPointerWorld(null);
  };

  const removeEdge = (e: React.MouseEvent, edgeId: string) => {
    e.stopPropagation();
    if (!editable || !onEdgesChange) return;
    onEdgesChange(edges.filter((ed) => ed.id !== edgeId));
  };

  const resetView = () => {
    setZoom(0.95);
    setPan({ x: 24, y: 24 });
  };

  // Compute SVG canvas extents so edges are never clipped
  const bounds = useMemo(() => {
    let maxX = 1200;
    let maxY = 700;
    for (const n of nodes) {
      maxX = Math.max(maxX, n.position.x + NODE_W + 240);
      maxY = Math.max(maxY, n.position.y + NODE_H + 240);
    }
    return { w: maxX, h: maxY };
  }, [nodes]);

  const draftLine = useMemo(() => {
    if (!connectFrom || !pointerWorld) return null;
    const src = nodeMap[connectFrom.sourceId];
    if (!src) return null;
    const p1 = getOutputPort(src, connectFrom.condition);
    return {
      d: bezierPath(p1.x, p1.y, pointerWorld.x, pointerWorld.y),
      color:
        connectFrom.condition === 'false'
          ? '#f43f5e'
          : connectFrom.condition === 'true'
            ? '#10b981'
            : '#818cf8',
    };
  }, [connectFrom, pointerWorld, nodeMap]);

  return (
    <div
      ref={containerRef}
      onPointerDown={handleBgPointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={handlePointerUp}
      data-dag-bg="1"
      className={`relative w-full ${heightClass} rounded-xl border border-slate-800 bg-slate-950 overflow-hidden select-none`}
      style={{
        backgroundImage: 'radial-gradient(rgba(148,163,184,0.16) 1px, transparent 1px)',
        backgroundSize: `${22 * zoom}px ${22 * zoom}px`,
        backgroundPosition: `${pan.x}px ${pan.y}px`,
      }}
    >
      {/* Top-right Controls */}
      <div
        className="absolute top-3 right-3 z-20 flex items-center gap-1.5 bg-slate-900/90 border border-slate-700/80 rounded-lg px-2 py-1 backdrop-blur"
        onPointerDown={(e) => e.stopPropagation()}
      >
        <button
          onClick={() => setZoom((z) => Math.max(0.45, Number((z - 0.1).toFixed(2))))}
          title="Zoom out"
          className="p-1 text-slate-300 hover:text-white rounded hover:bg-slate-800"
        >
          <ZoomOut className="w-3.5 h-3.5" />
        </button>
        <span className="text-[11px] font-mono text-slate-300 w-10 text-center">
          {Math.round(zoom * 100)}%
        </span>
        <button
          onClick={() => setZoom((z) => Math.min(1.5, Number((z + 0.1).toFixed(2))))}
          title="Zoom in"
          className="p-1 text-slate-300 hover:text-white rounded hover:bg-slate-800"
        >
          <ZoomIn className="w-3.5 h-3.5" />
        </button>
        <button
          onClick={resetView}
          title="Reset view"
          className="p-1 text-slate-300 hover:text-white rounded hover:bg-slate-800"
        >
          <RotateCcw className="w-3.5 h-3.5" />
        </button>
        {onAutoLayout && (
          <button
            onClick={onAutoLayout}
            title="Auto-layout DAG"
            className="ml-1 px-2 py-1 text-[11px] font-medium text-indigo-200 bg-indigo-600/25 hover:bg-indigo-600/40 border border-indigo-500/40 rounded flex items-center gap-1"
          >
            <LayoutGrid className="w-3 h-3" /> Layout
          </button>
        )}
      </div>

      {connectFrom && (
        <div className="absolute top-3 left-3 z-20 px-3 py-1.5 rounded-lg bg-indigo-950/90 border border-indigo-500/60 text-xs text-indigo-200">
          Connecting from <span className="font-mono">{connectFrom.sourceId}</span>
          {connectFrom.condition ? ` (${connectFrom.condition.toUpperCase()})` : ''} — click a target node&apos;s left port (or click background to cancel)
        </div>
      )}

      {/* Transform Layer */}
      <div
        data-dag-bg="1"
        style={{
          transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
          transformOrigin: '0 0',
          width: bounds.w,
          height: bounds.h,
          position: 'relative',
        }}
      >
        {/* SVG Edges */}
        <svg
          width={bounds.w}
          height={bounds.h}
          className="absolute inset-0 pointer-events-none"
          style={{ overflow: 'visible' }}
        >
          <defs>
            <marker id="dag-arrow-default" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M 0 1 L 7 4 L 0 7 z" fill="#818cf8" />
            </marker>
            <marker id="dag-arrow-true" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M 0 1 L 7 4 L 0 7 z" fill="#10b981" />
            </marker>
            <marker id="dag-arrow-false" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M 0 1 L 7 4 L 0 7 z" fill="#f43f5e" />
            </marker>
          </defs>
          {edges.map((ed) => {
            const src = nodeMap[ed.source];
            const tgt = nodeMap[ed.target];
            if (!src || !tgt) return null;
            const p1 = getOutputPort(src, ed.condition || '');
            const p2 = getInputPort(tgt);
            const d = bezierPath(p1.x, p1.y, p2.x, p2.y);
            const isTrue = ed.condition === 'true';
            const isFalse = ed.condition === 'false';
            const stroke = isTrue ? '#10b981' : isFalse ? '#f43f5e' : '#818cf8';
            const markerId = isTrue
              ? 'url(#dag-arrow-true)'
              : isFalse
                ? 'url(#dag-arrow-false)'
                : 'url(#dag-arrow-default)';
            const isHover = hoveredEdgeId === ed.id;
            return (
              <g
                key={ed.id}
                className="pointer-events-auto"
                onMouseEnter={() => setHoveredEdgeId(ed.id)}
                onMouseLeave={() => setHoveredEdgeId((prev) => (prev === ed.id ? null : prev))}
              >
                <path d={d} fill="none" stroke="transparent" strokeWidth={14} />
                <path
                  d={d}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={isHover ? 3 : 2}
                  strokeOpacity={isHover ? 1 : 0.8}
                  markerEnd={markerId}
                />
              </g>
            );
          })}
          {draftLine && (
            <path
              d={draftLine.d}
              fill="none"
              stroke={draftLine.color}
              strokeWidth={2}
              strokeDasharray="6 4"
            />
          )}
        </svg>

        {/* Edge midpoint pills / delete buttons */}
        {edges.map((ed) => {
          const src = nodeMap[ed.source];
          const tgt = nodeMap[ed.target];
          if (!src || !tgt) return null;
          const p1 = getOutputPort(src, ed.condition || '');
          const p2 = getInputPort(tgt);
          const mx = (p1.x + p2.x) / 2;
          const my = (p1.y + p2.y) / 2;
          const showDelete = editable && hoveredEdgeId === ed.id;
          if (!ed.condition && !showDelete) return null;
          return (
            <div
              key={`${ed.id}-pill`}
              onMouseEnter={() => setHoveredEdgeId(ed.id)}
              onMouseLeave={() => setHoveredEdgeId((prev) => (prev === ed.id ? null : prev))}
              style={{ left: mx, top: my, transform: 'translate(-50%, -50%)' }}
              className="absolute z-10 flex items-center gap-1"
            >
              {ed.condition && (
                <span
                  className={`px-1.5 py-0.5 rounded text-[9px] font-bold uppercase border ${
                    ed.condition === 'true'
                      ? 'bg-emerald-950/90 text-emerald-300 border-emerald-500/60'
                      : 'bg-rose-950/90 text-rose-300 border-rose-500/60'
                  }`}
                >
                  {ed.condition}
                </span>
              )}
              {showDelete && (
                <button
                  onClick={(e) => removeEdge(e, ed.id)}
                  title="Delete connection"
                  className="w-5 h-5 rounded-full bg-rose-600 hover:bg-rose-500 text-white flex items-center justify-center shadow"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          );
        })}

        {/* Node Cards */}
        {nodes.map((node) => {
          const st = TYPE_STYLES[node.type] || TYPE_STYLES.agent;
          const isSelected = selectedNodeId === node.id;
          const runStatus = taskStatusByNodeId?.[node.id];
          const bot = botMap[node.bot_id];
          const borderCls = runStatus?.status
            ? STATUS_BORDER[runStatus.status] || 'border-slate-700'
            : isSelected
              ? 'border-indigo-400 shadow-[0_0_0_2px_rgba(129,140,248,0.35)]'
              : 'border-slate-700/80 hover:border-slate-500';

          return (
            <div
              key={node.id}
              onPointerDown={(e) => {
                e.stopPropagation();
                onSelectNode?.(node.id);
                if (editable && onNodesChange) {
                  containerRef.current?.setPointerCapture(e.pointerId);
                  setDragNode({
                    id: node.id,
                    startClientX: e.clientX,
                    startClientY: e.clientY,
                    origX: node.position.x,
                    origY: node.position.y,
                  });
                }
              }}
              style={{
                left: node.position.x,
                top: node.position.y,
                width: NODE_W,
                minHeight: NODE_H,
              }}
              className={`absolute rounded-xl bg-slate-900/95 border border-l-4 ${st.accent} ${borderCls} p-3 cursor-pointer transition-shadow`}
            >
              {/* Input Port */}
              {node.type !== 'trigger' && (
                <button
                  type="button"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => finishConnection(e, node.id)}
                  title={connectFrom ? 'Connect here' : 'Input port'}
                  style={{ left: -8, top: NODE_H * 0.52 - 7 }}
                  className={`absolute w-3.5 h-3.5 rounded-full border-2 transition-transform ${
                    connectFrom
                      ? 'bg-indigo-400 border-white scale-125 animate-pulse'
                      : 'bg-slate-950 border-slate-500 hover:border-indigo-400'
                  }`}
                />
              )}

              {/* Output Port(s) */}
              {node.type === 'condition' ? (
                <>
                  <button
                    type="button"
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={(e) => startConnection(e, node.id, 'true')}
                    title="Connect TRUE branch"
                    style={{ right: -8, top: NODE_H * 0.34 - 7 }}
                    className="absolute w-3.5 h-3.5 rounded-full bg-emerald-500 border-2 border-slate-950 hover:scale-125 transition-transform"
                  />
                  <button
                    type="button"
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={(e) => startConnection(e, node.id, 'false')}
                    title="Connect FALSE branch"
                    style={{ right: -8, top: NODE_H * 0.72 - 7 }}
                    className="absolute w-3.5 h-3.5 rounded-full bg-rose-500 border-2 border-slate-950 hover:scale-125 transition-transform"
                  />
                </>
              ) : (
                <button
                  type="button"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => startConnection(e, node.id, '')}
                  title={editable ? 'Click to connect to another node' : 'Output port'}
                  style={{ right: -8, top: NODE_H * 0.52 - 7 }}
                  className="absolute w-3.5 h-3.5 rounded-full bg-indigo-500 border-2 border-slate-950 hover:scale-125 transition-transform"
                />
              )}

              {/* Header */}
              <div className="flex items-center justify-between gap-1.5 mb-1.5">
                <span className={`px-1.5 py-0.5 rounded border text-[9px] font-bold tracking-wider ${st.pill}`}>
                  {st.label}
                </span>
                {runStatus?.status ? (
                  <span
                    className={`px-1.5 py-0.5 rounded border text-[9px] font-semibold uppercase ${
                      STATUS_BADGE[runStatus.status] || STATUS_BADGE.pending
                    }`}
                  >
                    {runStatus.status}
                  </span>
                ) : (
                  <span className="text-[10px] font-mono text-slate-500 truncate">{node.id}</span>
                )}
              </div>

              {/* Title */}
              <div className="text-xs font-semibold text-white leading-snug line-clamp-2">
                {node.label || node.id}
              </div>

              {/* Footer metadata */}
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
                <span className="text-indigo-300 font-mono">
                  {bot?.avatar ? `${bot.avatar} ` : ''}@{node.bot_id}
                </span>
                {node.type === 'tool' && node.tool_name && (
                  <span className="px-1.5 py-0.5 rounded bg-cyan-950/70 border border-cyan-800/70 text-cyan-300 font-mono truncate max-w-[115px]">
                    {node.tool_name}
                  </span>
                )}
                {node.type === 'condition' && node.condition_expr && (
                  <span className="px-1.5 py-0.5 rounded bg-violet-950/70 border border-violet-800/70 text-violet-300 font-mono truncate max-w-[125px]">
                    {node.condition_expr}
                  </span>
                )}
                {node.model_policy && (
                  <span className="px-1 py-0.5 rounded bg-slate-800 text-slate-300 font-mono">
                    {node.model_policy}
                  </span>
                )}
                {runStatus?.model_used && (
                  <span className="px-1 py-0.5 rounded bg-slate-800/90 text-slate-400 font-mono truncate max-w-[110px]">
                    {runStatus.model_used}
                  </span>
                )}
              </div>
            </div>
          );
        })}

        {nodes.length === 0 && (
          <div className="absolute inset-0 flex items-center justify-center text-sm text-slate-500 pointer-events-none">
            Add nodes from the toolbar to build your DAG workflow.
          </div>
        )}
      </div>
    </div>
  );
}
