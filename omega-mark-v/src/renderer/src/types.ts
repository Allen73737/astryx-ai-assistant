export interface ToolEvent {
  id: string
  tool: string
  args?: Record<string, unknown>
  result?: string
  duration_ms?: number
  status?: 'ok' | 'error' | 'running'
  image?: string | null
  step?: number
}

export interface AttachmentMeta {
  name: string
  kind: 'image' | 'document'
  data_url?: string
  content_text?: string
  size?: number
  indexed_chunks?: number
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  reasoning?: string
  tool_events?: ToolEvent[]
  attachments?: AttachmentMeta[]
  memories_saved?: string[]
  model?: string
  latency_ms?: number
  created_at: string
}

export interface Conversation {
  id: string
  title: string
  summary: string
  mode: string
  pinned: number
  message_count: number
  created_at: string
  updated_at: string
}

export interface MemoryItem {
  id: string
  content: string
  category: string
  importance: number
  pinned: boolean
  source: string
  tags: string[]
  access_count: number
  created_at: string
  updated_at: string
  score?: number
}

export interface MemoryStats {
  total_memories: number
  pinned_memories: number
  categories: Record<string, number>
  chroma_vectors: number
  graph_entities: number
  graph_relations: number
  knowledge_folder: string
}

export interface GraphData {
  nodes: { id: string; name: string; type: string; degree: number }[]
  edges: { source: string; target: string; relation: string }[]
  total_nodes: number
  total_edges: number
}

export interface TelemetryData {
  hostname: string
  ip: string
  cpu_percent: number
  cpu_cores: number
  cpu_per_core: number[]
  ram_percent: number
  ram_used_gb: number
  ram_total_gb: number
  swap_percent: number
  disks: { mount: string; used_gb: number; total_gb: number; percent: number }[]
  battery: { percent: number; plugged: boolean } | null
  net_sent_mb: number
  net_recv_mb: number
  uptime_hours: number
  boot_time: string
  process_count: number
}

export interface ProcessItem {
  pid: number
  name: string
  ram_percent: number
  ram_mb: number
  cpu_percent: number
}

export interface WindowItem {
  hwnd: number
  pid: number
  title: string
}

export interface TaskItem {
  id: string
  title: string
  notes: string
  priority: 'low' | 'medium' | 'high' | 'critical'
  status: 'open' | 'done'
  due_at: string
  created_at: string
}

export interface ReminderItem {
  id: string
  message: string
  trigger_at: string
  repeat: 'none' | 'hourly' | 'daily' | 'weekly'
  fired: number
}

export interface SentinelAlert {
  id: string
  level: 'reminder' | 'warning' | 'critical' | 'info'
  title: string
  message: string
  timestamp: string
}

export interface AuditEntry {
  timestamp: string
  action: string
  status?: string
  duration_ms?: number
  args: Record<string, unknown>
  result: string
}

export interface VoiceProfile {
  id: string
  label: string
  lang: string
}

export interface AstryxSettings {
  mode: string
  local_only: boolean
  tts_enabled: boolean
  voice_profile: string
  voice_rate: number
  voice_pitch: number
  whisper_engine: string
  auto_memory: boolean
  auto_compaction: boolean
  proactive_sentinel: boolean
  max_tool_steps: number
  reasoning_effort: string
  user_name: string
  custom_instructions: string
  safe_delete: boolean
  clap_trigger: boolean
  theme: string
}
