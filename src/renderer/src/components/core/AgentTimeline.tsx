import { useState } from 'react'
import { useJarvisStore, type AgentStep } from '@/stores/jarvis.store'

/** Human wording for the tool tags the model calls (backend core/tool_registry.py) */
const TOOL_LABEL: Record<string, string> = {
  LIVEWEB: 'Checking live sources', BROWSE: 'Using your browser', APP: 'Opening apps',
  WEBAGENT: 'Operating the browser', JOB: 'Starting background job', FILES: 'Searching your files', INDEX: 'Searching your files',
  ACTIVITY: 'Checking activity memory', HISTORY: 'Recalling past conversations', HOME: 'Smart home', MCP: 'MCP tool',
  SEARCH: 'Searching the web', RESEARCH: 'Researching sources', SCRAPE: 'Reading the page', WEB: 'Opening link',
  CMD: 'Running command', PYTHON: 'Running Python', SANDBOX: 'Running in sandbox', FILE: 'Writing file',
  FILEMANAGE: 'Managing files', WEATHER: 'Checking weather', CALENDAR: 'Checking calendar', MAIL: 'Reading mail',
  ROUTINE: 'Scheduling', TODO: 'Updating to-dos', NOTES: 'Updating notes', MEMORY: 'Consulting memory',
  BRIEFING: 'Building briefing', NEWS: 'Compiling news', MARKET: 'Fetching markets', STOCKS: 'Fetching stocks',
  SYSTEM: 'System control', SCREEN: 'Looking at screen', VISION: 'Analysing screen', PPT: 'Designing slides',
  CHART: 'Drawing chart', TRANSLATE: 'Translating', GIT: 'Running git', DOCKER: 'Running docker',
  PROTOCOL: 'Running protocol', SENTINEL: 'System health sweep', DELEGATE: 'Delegating to sub-agent',
  AGENT: 'Autonomous agent', DEBATE: 'Debate arena', ANALYST: 'Analysing data', REVIEW: 'Reviewing code',
  IMAGEN: 'Generating image', TASKMGR: 'Checking processes', CLIPBOARD: 'Clipboard', SPEEDTEST: 'Speed test',
}

const label = (tool: string): string => TOOL_LABEL[tool] ?? tool.charAt(0) + tool.slice(1).toLowerCase()
const secs = (ms?: number): string => (ms === undefined ? '' : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`)

function StepRow({ step }: { step: AgentStep }): React.JSX.Element {
  return (
    <li className="flex items-start gap-2.5 py-1">
      <span className="mt-[5px] flex h-2 w-2 shrink-0 items-center justify-center">
        {step.status === 'running' ? (
          <span className="h-2 w-2 animate-ping rounded-full bg-[var(--color-astryx-cyan)]" />
        ) : (
          <span className={`h-2 w-2 rounded-full ${step.status === 'error' ? 'bg-red-400' : 'bg-emerald-400'}`} />
        )}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-3">
          <span className={`text-[12.5px] ${step.status === 'error' ? 'text-red-200' : 'text-white/80'}`}>
            {label(step.tool)}
            {step.status === 'running' && '…'}
          </span>
          <span className="shrink-0 font-mono text-[10.5px] text-white/35">{secs(step.ms)}</span>
        </div>
        {(step.input || step.output) && (
          <p className="truncate font-mono text-[11px] text-white/35" title={step.output || step.input}>
            {step.status === 'error' ? step.output : step.input}
          </p>
        )}
      </div>
    </li>
  )
}

/** Live view of the agent loop for the request in flight; collapses to a summary when it finishes. */
export function AgentTimeline({ busy }: { busy: boolean }): React.JSX.Element | null {
  const steps = useJarvisStore((s) => s.agentSteps)
  const [open, setOpen] = useState(false)
  if (steps.length === 0) return null

  const running = steps.some((s) => s.status === 'running')
  const failed = steps.filter((s) => s.status === 'error').length
  const total = steps.reduce((t, s) => t + (s.ms ?? 0), 0)
  const expanded = busy || running || open

  return (
    <div className="flex justify-start">
      <div className="ui-card w-full max-w-[88%] px-3.5 py-2">
        <button
          onClick={() => setOpen(!open)}
          className="flex w-full cursor-pointer items-center justify-between gap-3 text-left"
          aria-expanded={expanded}
        >
          <span className="ui-eyebrow">{running ? 'Working' : `Agent · ${steps.length} step${steps.length === 1 ? '' : 's'}`}</span>
          <span className="font-mono text-[10.5px] text-white/35">
            {failed > 0 && <span className="mr-2 text-red-300">{failed} failed</span>}
            {!running && secs(total)}
            {!busy && !running && <span className="ml-2">{open ? '▴' : '▾'}</span>}
          </span>
        </button>
        {expanded && (
          <ol className="mt-1 border-l border-white/10 pl-2.5">
            {steps.map((s) => <StepRow key={s.id} step={s} />)}
          </ol>
        )}
      </div>
    </div>
  )
}
