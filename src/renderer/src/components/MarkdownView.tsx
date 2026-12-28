import React, { useState } from 'react'

interface Props {
  content: string
}

function openLink(url: string): void {
  if (window.api?.openExternal) {
    window.api.openExternal(url)
  } else {
    window.open(url, '_blank', 'noopener,noreferrer')
  }
}

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = []
  const rx = /(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^)]+\)|https?:\/\/[^\s)<>]+)/g
  let last = 0
  let match: RegExpExecArray | null
  let idx = 0

  while ((match = rx.exec(text)) !== null) {
    if (match.index > last) {
      tokens.push(text.slice(last, match.index))
    }
    const raw = match[0]
    const k = `${keyPrefix}-${idx++}`
    if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push(<strong key={k}>{raw.slice(2, -2)}</strong>)
    } else if (raw.startsWith('*') && raw.endsWith('*')) {
      tokens.push(<em key={k}>{raw.slice(1, -1)}</em>)
    } else if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push(
        <code key={k} className="md-inline-code">
          {raw.slice(1, -1)}
        </code>
      )
    } else if (raw.startsWith('[')) {
      const lm = /^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/.exec(raw)
      if (lm) {
        tokens.push(
          <a
            key={k}
            href={lm[2]}
            className="md-link"
            onClick={(e) => {
              e.preventDefault()
              openLink(lm[2])
            }}
          >
            {lm[1]}
          </a>
        )
      } else {
        tokens.push(raw)
      }
    } else if (/^https?:\/\//.test(raw)) {
      const clean = raw.replace(/[.,;!?]+$/, '')
      tokens.push(
        <a
          key={k}
          href={clean}
          className="md-link"
          onClick={(e) => {
            e.preventDefault()
            openLink(clean)
          }}
        >
          {clean}
        </a>
      )
      if (clean.length < raw.length) tokens.push(raw.slice(clean.length))
    }
    last = match.index + raw.length
  }
  if (last < text.length) tokens.push(text.slice(last))
  return tokens
}

function CodeBlock({ lang, code }: { lang: string; code: string }): React.ReactElement {
  const [copied, setCopied] = useState(false)
  const handleCopy = (): void => {
    if (window.api?.copyText) window.api.copyText(code)
    else navigator.clipboard?.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="md-code-block">
      <div className="md-code-header">
        <span className="md-code-lang">{lang || 'code'}</span>
        <button type="button" className="md-copy-btn" onClick={handleCopy}>
          {copied ? 'COPIED' : 'COPY'}
        </button>
      </div>
      <pre className="md-pre">
        <code>{code}</code>
      </pre>
    </div>
  )
}

export function MarkdownView({ content }: Props): React.ReactElement {
  const blocks: React.ReactNode[] = []
  const parts = content.split(/(```[\s\S]*?```)/g)

  parts.forEach((part, pIdx) => {
    if (part.startsWith('```') && part.endsWith('```')) {
      const inner = part.slice(3, -3)
      const nl = inner.indexOf('\n')
      const lang = nl >= 0 ? inner.slice(0, nl).trim() : ''
      const code = nl >= 0 ? inner.slice(nl + 1).replace(/\n$/, '') : inner
      blocks.push(<CodeBlock key={`cb-${pIdx}`} lang={lang} code={code} />)
      return
    }

    const lines = part.split('\n')
    let i = 0
    while (i < lines.length) {
      const line = lines[i]
      const trimmed = line.trim()
      if (!trimmed) {
        i++
        continue
      }
      // Headings
      const hm = /^(#{1,4})\s+(.*)$/.exec(trimmed)
      if (hm) {
        const level = hm[1].length
        const cls = `md-h md-h${level}`
        blocks.push(
          <div key={`h-${pIdx}-${i}`} className={cls}>
            {renderInline(hm[2], `hi-${pIdx}-${i}`)}
          </div>
        )
        i++
        continue
      }
      // Horizontal rule
      if (/^[-*_]{3,}$/.test(trimmed)) {
        blocks.push(<hr key={`hr-${pIdx}-${i}`} className="md-hr" />)
        i++
        continue
      }
      // Blockquote
      if (trimmed.startsWith('> ')) {
        blocks.push(
          <blockquote key={`bq-${pIdx}-${i}`} className="md-quote">
            {renderInline(trimmed.slice(2), `bqi-${pIdx}-${i}`)}
          </blockquote>
        )
        i++
        continue
      }
      // Markdown Table
      if (trimmed.includes('|') && i + 1 < lines.length && /^\|?[\s:-]+\|/.test(lines[i + 1].trim())) {
        const parseRow = (r: string): string[] =>
          r
            .trim()
            .replace(/^\|/, '')
            .replace(/\|$/, '')
            .split('|')
            .map((c) => c.trim())
        const headers = parseRow(line)
        i += 2
        const rows: string[][] = []
        while (i < lines.length && lines[i].trim().includes('|')) {
          rows.push(parseRow(lines[i]))
          i++
        }
        blocks.push(
          <div key={`tbl-${pIdx}-${i}`} className="md-table-wrap">
            <table className="md-table">
              <thead>
                <tr>
                  {headers.map((h, hi) => (
                    <th key={hi}>{renderInline(h, `th-${pIdx}-${i}-${hi}`)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, ri) => (
                  <tr key={ri}>
                    {row.map((cell, ci) => (
                      <td key={ci}>{renderInline(cell, `td-${pIdx}-${i}-${ri}-${ci}`)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
        continue
      }
      // Bullet list
      if (/^[-*•]\s+/.test(trimmed)) {
        const items: React.ReactNode[] = []
        while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
          const itemText = lines[i].trim().replace(/^[-*•]\s+/, '')
          items.push(<li key={`li-${pIdx}-${i}`}>{renderInline(itemText, `lii-${pIdx}-${i}`)}</li>)
          i++
        }
        blocks.push(
          <ul key={`ul-${pIdx}-${i}`} className="md-list">
            {items}
          </ul>
        )
        continue
      }
      // Numbered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items: React.ReactNode[] = []
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          const itemText = lines[i].trim().replace(/^\d+\.\s+/, '')
          items.push(<li key={`oli-${pIdx}-${i}`}>{renderInline(itemText, `olii-${pIdx}-${i}`)}</li>)
          i++
        }
        blocks.push(
          <ol key={`ol-${pIdx}-${i}`} className="md-list md-olist">
            {items}
          </ol>
        )
        continue
      }
      // Paragraph
      blocks.push(
        <p key={`p-${pIdx}-${i}`} className="md-p">
          {renderInline(line, `pi-${pIdx}-${i}`)}
        </p>
      )
      i++
    }
  })

  return <div className="md-root">{blocks}</div>
}
