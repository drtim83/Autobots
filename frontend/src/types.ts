export interface Bot {
  id: string;
  name: string;
  role: string;
  avatar: string;
  description: string;
  model_policy: 'local' | 'gemini' | 'auto' | 'fallback';
  gemini_tier: 'flash' | 'pro';
  enabled_tools: string[];
  enabled_skills: string[];
  heartbeat_minutes: number;
  sandbox_dir: string;
  telegram_token_env_key: string;
  telegram_topic_id: number | null;
  active: boolean;
  files: Record<string, string>;
  path: string;
}

export interface PrereqCheck {
  id: string;
  name: string;
  ok: boolean;
  required: boolean;
  detail: string;
  install_hint: string;
}

export interface CatalogModel {
  id: string;
  name: string;
  filename: string;
  size_gb: number;
  ram_required_gb: number;
  recommended_for_8gb: boolean;
  kind: 'chat' | 'embedding';
  description: string;
  url: string;
  installed: boolean;
  installed_path: string;
}

export interface DownloadState {
  id: string;
  filename: string;
  status: string;
  downloaded_bytes: number;
  total_bytes: number;
  percent: number;
  error: string;
}

export interface MacRelayStats {
  online: boolean;
  chip?: string;
  ram_total_gb?: number;
  ram_available_gb?: number;
  ram_used_pct?: number;
  disk_summary?: string;
  battery_short?: string;
  llama_healthy?: boolean;
  llama_model?: string;
  llama_ram_mb?: number;
  embed_healthy?: boolean;
  embed_model?: string;
  embed_ram_mb?: number;
}

export interface PrereqReport {
  system: {
    os: string;
    chip: string;
    ram_total_gb: number;
    ram_available_gb: number;
    recommendation: string;
    mac?: MacRelayStats;
  };
  checks: PrereqCheck[];
  ready_for_chat: boolean;
  models: LocalModel[];
  catalog: CatalogModel[];
  downloads: Record<string, DownloadState>;
}

export interface LocalModel {
  name: string;
  path: string;
  size_mb: number;
  size_gb: number;
  is_embedding: boolean;
  source_dir: string;
  relayed?: boolean;
}

export interface LlamaStatus {
  binary_found: boolean;
  binary_path: string;
  running: boolean;
  managed_by_autobots: boolean;
  relayed_from_mac?: boolean;
  active_model_name?: string;
  healthy: boolean;
  pid: number | null;
  model_path: string;
  host: string;
  port: number;
  ctx_size: number;
  gpu_layers: number;
  process_ram_mb: number;
  system_ram_total_gb: number;
  system_ram_used_pct: number;
  system_ram_available_gb: number;
  mac?: MacRelayStats;
}

export interface ToolItem {
  name: string;
  source: 'curated' | 'custom';
  category: string;
  risk_level: 'safe' | 'requires_approval';
  description: string;
  parameters: Record<string, unknown>;
  path?: string;
  code?: string;
}

export interface SkillItem {
  slug: string;
  source: 'curated' | 'custom';
  name: string;
  description: string;
  category: string;
  origin_inspiration: string;
  recommended_tools: string[];
  content: string;
  body: string;
  path: string;
}

export type DagNodeType = 'trigger' | 'agent' | 'tool' | 'condition' | 'merge';

export interface DagNode {
  id: string;
  label: string;
  type: DagNodeType;
  bot_id: string;
  instruction: string;
  tool_name: string;
  tool_args: Record<string, unknown>;
  model_policy: string;
  condition_expr: string;
  max_iterations?: number;
  position: { x: number; y: number };
  n8n_meta?: Record<string, unknown>;
}

export interface DagEdge {
  id: string;
  source: string;
  target: string;
  label?: string;
  condition?: '' | 'true' | 'false';
}

export interface SwarmWorkflow {
  id: string;
  name: string;
  description: string;
  coordinator_bot_id: string;
  nodes: DagNode[];
  edges: DagEdge[];
  is_template: boolean;
  source_format: string;
  schedules?: CronJob[];
  created_at: string;
  updated_at: string;
}

export interface SwarmRun {
  id: string;
  goal: string;
  coordinator_bot_id: string;
  status: string;
  max_steps: number;
  max_workers: number;
  final_summary: string;
  source_channel: string;
  workflow_id?: string;
  dag?: { nodes: DagNode[]; edges: DagEdge[] } | null;
  created_at: string;
  completed_at: string;
  tasks?: SwarmTask[];
  messages?: SwarmMessage[];
}

export interface SwarmTask {
  id: string;
  run_id: string;
  worker_bot_id: string;
  role: string;
  instruction: string;
  status: string;
  result: string;
  model_used: string;
  node_id?: string;
  depends_on?: string[];
  step_type?: DagNodeType | string;
  tool_name?: string;
  tool_args?: Record<string, unknown>;
  model_policy?: string;
  condition_expr?: string;
  position_x?: number;
  position_y?: number;
}

export interface SwarmMessage {
  id: string;
  run_id: string;
  sender: string;
  kind: string;
  content: string;
  created_at: string;
}

export interface ApprovalItem {
  id: string;
  bot_id: string;
  session_id: string;
  tool_name: string;
  arguments_json: string;
  reason: string;
  status: string;
  resolved_by: string;
  created_at: string;
}

export interface MemoryItem {
  id: string;
  bot_id: string;
  content: string;
  tags: string;
  importance: number;
  created_at: string;
}

export interface CronJob {
  id: string;
  bot_id: string;
  name: string;
  cron_expr: string;
  prompt: string;
  enabled: number;
  last_run_at: string;
  next_run_at: string;
  last_result: string;
  target_type?: 'bot' | 'swarm_workflow';
  workflow_id?: string;
}

export interface WorkspaceFolder {
  id: string;
  workspace_id: string;
  name: string;
  sort_order: number;
  created_at: string;
}

export interface WorkspaceThread {
  id: string;
  workspace_id: string;
  folder_id: string;
  title: string;
  pinned: number;
  created_at: string;
  updated_at: string;
}

export interface Workspace {
  id: string;
  name: string;
  icon: string;
  description: string;
  brief: string;
  default_bot_id: string;
  bot_ids: string[];
  folders: WorkspaceFolder[];
  threads: WorkspaceThread[];
  created_at: string;
  updated_at: string;
}

export interface CitationItem {
  doc_id: string;
  title: string;
  page_label: string;
  citation: string;
  snippet: string;
}

export interface WorkspaceMessage {
  id: string;
  thread_id: string;
  sender_type: 'user' | 'bot';
  sender_bot_id: string;
  content: string;
  mentions: string[];
  citations: CitationItem[];
  tool_calls: Array<Record<string, unknown>>;
  model_used: string;
  handoff_from: string;
  created_at: string;
}

export interface KnowledgeDoc {
  id: string;
  scope_type: 'workspace' | 'bot' | 'global';
  scope_id: string;
  title: string;
  filename: string;
  source_type: string;
  source_ref: string;
  mime_type: string;
  char_count: number;
  chunk_count: number;
  embedded_count?: number;
  enabled: number;
  created_at: string;
}

export interface KnowledgeHit {
  chunk_id: string;
  doc_id: string;
  title: string;
  filename: string;
  scope_type: string;
  scope_id: string;
  page_label: string;
  chunk_index: number;
  citation: string;
  snippet: string;
  content: string;
}
