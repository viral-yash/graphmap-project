import React, { useMemo } from 'react';
import type { EntityNode, RelationshipEdge } from '../types';

const TYPE_COLORS: Record<string, string> = {
  Service: '#4f8cff',
  Endpoint: '#22d3ee',
  Event: '#a78bfa',
  Table: '#f59e0b',
  Test: '#22c55e',
  JiraIssue: '#38bdf8',
  Document: '#fb7185',
  Team: '#94a3b8',
  File: '#64748b',
  Class: '#818cf8',
  Function: '#34d399',
  Package: '#cbd5e1',
};

interface Props {
  nodes: EntityNode[];
  edges: RelationshipEdge[];
  selectedId: string | null;
  onSelect: (node: EntityNode) => void;
}

export const GraphCanvas: React.FC<Props> = ({ nodes, edges, selectedId, onSelect }) => {
  const width = 820;
  const height = 500;

  const positioned = useMemo(() => {
    const cx = width / 2;
    const cy = height / 2;
    const maxDisplay = nodes.slice(0, 32);
    const map = new Map<string, { x: number; y: number; node: EntityNode }>();
    const rOuter = 190;
    const rInner = 95;

    maxDisplay.forEach((node, idx) => {
      const isCore = node.entity_type === 'Service' || node.entity_type === 'Endpoint';
      const ring = isCore ? rInner : rOuter;
      const angle = (idx / Math.max(maxDisplay.length, 1)) * Math.PI * 2 - Math.PI / 2;
      const jitter = (idx % 2 === 0 ? 1 : -1) * 18;
      map.set(node.entity_id, {
        x: cx + Math.cos(angle) * (ring + jitter),
        y: cy + Math.sin(angle) * (ring + jitter * 0.6),
        node,
      });
    });
    return map;
  }, [nodes]);

  const visibleEdges = edges.filter(
    (e) => positioned.has(e.source_entity_id) && positioned.has(e.target_entity_id)
  );

  if (nodes.length === 0) {
    return (
      <div className="card" style={{ minHeight: 420, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <p className="muted">No entities found for the selected filter.</p>
      </div>
    );
  }

  return (
    <div className="card" style={{ padding: 10, overflow: 'hidden' }}>
      <svg viewBox={`0 0 ${width} ${height}`} style={{ width: '100%', height: 480, background: '#0b1224', borderRadius: 8 }}>
        <defs>
          <marker id="arrow" markerWidth="8" markerHeight="8" refX="18" refY="3" orient="auto">
            <path d="M0,0 L0,6 L7,3 z" fill="#4e6394" />
          </marker>
          <marker id="arrow-inferred" markerWidth="8" markerHeight="8" refX="18" refY="3" orient="auto">
            <path d="M0,0 L0,6 L7,3 z" fill="#f59e0b" />
          </marker>
        </defs>

        {visibleEdges.map((edge) => {
          const src = positioned.get(edge.source_entity_id)!;
          const tgt = positioned.get(edge.target_entity_id)!;
          const inferred = edge.verification_status === 'INFERRED';
          const mx = (src.x + tgt.x) / 2;
          const my = (src.y + tgt.y) / 2;
          return (
            <g key={edge.relationship_id}>
              <line
                x1={src.x}
                y1={src.y}
                x2={tgt.x}
                y2={tgt.y}
                stroke={inferred ? '#f59e0b' : '#4e6394'}
                strokeWidth={inferred ? 1.5 : 1.75}
                strokeDasharray={inferred ? '5 4' : undefined}
                markerEnd={inferred ? 'url(#arrow-inferred)' : 'url(#arrow)'}
                opacity={0.8}
              />
              <text x={mx} y={my - 4} fill="#8ea3cc" fontSize={9} textAnchor="middle">
                {edge.relationship_type}
              </text>
            </g>
          );
        })}

        {Array.from(positioned.values()).map(({ x, y, node }) => {
          const color = TYPE_COLORS[node.entity_type] || '#94a3b8';
          const selected = node.entity_id === selectedId;
          const label = node.display_name.length > 22 ? node.display_name.slice(0, 20) + '…' : node.display_name;
          return (
            <g key={node.entity_id} onClick={() => onSelect(node)} style={{ cursor: 'pointer' }}>
              <circle
                cx={x}
                cy={y}
                r={selected ? 21 : 16}
                fill={color}
                fillOpacity={0.22}
                stroke={selected ? '#fff' : color}
                strokeWidth={selected ? 2.5 : 1.8}
              />
              <circle cx={x} cy={y} r={5} fill={color} />
              <text x={x} y={y + 30} fill="#e6ecf8" fontSize={10.5} fontWeight={selected ? 700 : 500} textAnchor="middle">
                {label}
              </text>
              <text x={x} y={y + 42} fill="#8ea3cc" fontSize={8.5} textAnchor="middle">
                {node.entity_type}
              </text>
            </g>
          );
        })}
      </svg>
      <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', padding: '10px 6px 2px', fontSize: 11, color: '#93a4c8' }}>
        <span>Solid edge = VERIFIED / HUMAN_CONFIRMED</span>
        <span style={{ color: '#fcd34d' }}>Dashed edge = INFERRED</span>
        <span>Showing {positioned.size} of {nodes.length} entities</span>
      </div>
    </div>
  );
};
