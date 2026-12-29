import React from 'react'
import type { GraphData } from '../types'

interface Props {
  graph: GraphData | null
  onDeleteEntity?: (id: string) => void
}

export function MemoryGraphView({ graph, onDeleteEntity }: Props): React.ReactElement {
  if (!graph || graph.nodes.length === 0) {
    return (
      <div className="empty-state">
        Knowledge Graph is empty yet. Chat with Astryx or add facts to watch entities connect automatically.
      </div>
    )
  }

  const w = 310
  const h = 230
  const cx = w / 2
  const cy = h / 2
  const visibleNodes = graph.nodes.slice(0, 18)
  const positions = new Map<string, { x: number; y: number }>()

  visibleNodes.forEach((node, idx) => {
    const angle = (idx / visibleNodes.length) * Math.PI * 2 - Math.PI / 2
    const radius = visibleNodes.length === 1 ? 0 : idx % 2 === 0 ? 84 : 58
    positions.set(node.id, {
      x: cx + Math.cos(angle) * radius,
      y: cy + Math.sin(angle) * radius * 0.85
    })
  })

  return (
    <div className="graph-card">
      <svg viewBox={`0 0 ${w} ${h}`} className="graph-svg">
        {graph.edges.map((edge, i) => {
          const s = positions.get(edge.source)
          const t = positions.get(edge.target)
          if (!s || !t) return null
          const mx = (s.x + t.x) / 2
          const my = (s.y + t.y) / 2
          return (
            <g key={i}>
              <line x1={s.x} y1={s.y} x2={t.x} y2={t.y} stroke="var(--accent-soft)" strokeWidth="1.2" />
              <text x={mx} y={my - 2} fill="var(--text-dim)" fontSize="7" textAnchor="middle">
                {edge.relation.replace(/_/g, ' ').slice(0, 14)}
              </text>
            </g>
          )
        })}
        {visibleNodes.map((node) => {
          const pos = positions.get(node.id)!
          const r = Math.min(18, 9 + node.degree * 2)
          return (
            <g
              key={node.id}
              className="graph-node"
              onDoubleClick={() => onDeleteEntity?.(node.id)}
            >
              <title>{`${node.name} (${node.type}) — double-click to remove`}</title>
              <circle cx={pos.x} cy={pos.y} r={r} fill="rgba(0, 242, 254, 0.14)" stroke="var(--accent)" strokeWidth="1.4" />
              <text x={pos.x} y={pos.y + r + 9} fill="var(--text-main)" fontSize="8" textAnchor="middle">
                {node.name.slice(0, 14)}
              </text>
            </g>
          )
        })}
      </svg>
      <div className="graph-caption">
        {graph.total_nodes} entities • {graph.total_edges} links (double-click node to prune)
      </div>
    </div>
  )
}
