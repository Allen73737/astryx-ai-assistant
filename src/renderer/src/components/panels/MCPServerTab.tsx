import React, { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'
import { useWsEvent } from '@/hooks/useWsEvent'

interface MCPServer {
  name: string
  command: string
  args: string[]
  running: boolean
  error: string
  tools: { name: string; description: string }[]
}

const EXAMPLES = [
  { name: 'filesystem', command: 'npx -y @modelcontextprotocol/server-filesystem C:\\Users\\me\\Documents' },
  { name: 'memory', command: 'npx -y @modelcontextprotocol/server-memory' },
  { name: 'sqlite', command: 'uvx mcp-server-sqlite --db-path C:\\path\\to\\data.db' },
]

/**
 * MCP servers — every tool a registered server offers is handed to Astryx's agent automatically
 * (backend core/mcp_runner.py). Registering runs a program, so it's accepted only from this computer.
 */
export const MCPServerTab: React.FC = () => {
  const send = useJarvisStore((s) => s.sendWsMessage)
  const ws = useJarvisStore((s) => s.ws)
  const [servers, setServers] = useState<MCPServer[]>([])
  const [name, setName] = useState('')
  const [command, setCommand] = useState('')
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState<string | null>(null)

  useWsEvent<{ servers: MCPServer[] }>('mcp_data', (p) => {
    setServers(p.servers)
    setBusy(false)
  })

  useEffect(() => {
    if (ws) send('mcp_list', {})
  }, [ws, send])

  const register = (e: React.FormEvent): void => {
    e.preventDefault()
    if (!name.trim() || !command.trim()) return
    setBusy(true)
    send('mcp_register', { name: name.trim(), command: command.trim() })
    setOpen(name.trim())
    setName('')
    setCommand('')
  }

  return (
    <div className="custom-scrollbar h-full space-y-4 overflow-y-auto p-4 text-white/85">
      <div>
        <h2 className="ui-eyebrow">MCP servers</h2>
        <p className="mt-1 max-w-lg text-[12.5px] text-white/45">
          Plug in any Model Context Protocol server. Its tools are discovered and offered to Astryx automatically,
          and it restarts with Astryx.
        </p>
      </div>

      <form onSubmit={register} className="ui-card space-y-3 p-4">
        <div className="grid grid-cols-[1fr_2fr] gap-3">
          <label className="space-y-1">
            <span className="text-[12px] text-white/50">Name</span>
            <input className="ui-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="filesystem" />
          </label>
          <label className="space-y-1">
            <span className="text-[12px] text-white/50">Command</span>
            <input className="ui-input font-mono text-[12.5px]" value={command} onChange={(e) => setCommand(e.target.value)}
              placeholder="npx -y @modelcontextprotocol/server-filesystem C:\Users\me\Documents" />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" className="ui-btn ui-btn-primary" disabled={busy || !name.trim() || !command.trim()}>
            {busy ? 'Starting…' : 'Connect server'}
          </button>
          <span className="text-[12px] text-white/35">Examples:</span>
          {EXAMPLES.map((ex) => (
            <button key={ex.name} type="button" className="cursor-pointer text-[12px] text-white/50 underline-offset-2 hover:text-white hover:underline"
              onClick={() => { setName(ex.name); setCommand(ex.command) }}>
              {ex.name}
            </button>
          ))}
        </div>
      </form>

      {servers.length === 0 ? (
        <p className="text-[13px] text-white/45">No servers yet.</p>
      ) : (
        <ul className="space-y-2">
          {servers.map((s) => (
            <li key={s.name} className="ui-card p-3.5">
              <div className="flex items-start justify-between gap-3">
                <button className="min-w-0 cursor-pointer text-left" onClick={() => setOpen(open === s.name ? null : s.name)}>
                  <p className="text-[13.5px] font-medium text-white">
                    {s.name}
                    <span className={`ml-2 text-[11.5px] font-normal ${s.running ? 'text-emerald-300' : s.error ? 'text-red-300' : 'text-white/40'}`}>
                      {s.running ? `running · ${s.tools.length} tool${s.tools.length === 1 ? '' : 's'}` : s.error ? 'failed to start' : 'stopped'}
                    </span>
                  </p>
                  <p className="truncate font-mono text-[11.5px] text-white/40" title={[s.command, ...s.args].join(' ')}>{[s.command, ...s.args].join(' ')}</p>
                </button>
                <button className="ui-btn ui-btn-danger shrink-0 py-1 text-[12px]" onClick={() => send('mcp_remove', { name: s.name })}>Remove</button>
              </div>
              {open === s.name && (
                <div className="mt-2 border-t border-[var(--ui-border)] pt-2">
                  {s.error && <p className="mb-2 text-[12px] text-red-300">{s.error}</p>}
                  {s.tools.length ? (
                    <ul className="space-y-1">
                      {s.tools.map((t) => (
                        <li key={t.name} className="text-[12px]"><span className="font-mono text-white/80">{t.name}</span> <span className="text-white/45">— {t.description}</span></li>
                      ))}
                    </ul>
                  ) : !s.error && <p className="text-[12px] text-white/40">No tools discovered.</p>}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
