const BASE = '';

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.detail || err.error || msg;
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => req<Record<string, unknown>>('/api/health'),
  prerequisites: () => req<import('./types').PrereqReport>('/api/prerequisites'),
  installLlama: () => req<{ ok: boolean; error?: string; output?: string }>('/api/prerequisites/install-llama', { method: 'POST' }),
  downloadModel: (id: string) => req<{ status: string }>(`/api/prerequisites/download-model/${id}`, { method: 'POST' }),
  cancelDownload: (id: string) => req<{ status: string }>(`/api/prerequisites/cancel-download/${id}`, { method: 'POST' }),
  testGemini: (value?: string) => req<{ ok: boolean; model?: string; reply?: string; models?: string[]; error?: string }>('/api/prerequisites/test-gemini', { method: 'POST', body: JSON.stringify({ value }) }),
  listGeminiModels: (value?: string) => req<{ ok: boolean; models: string[]; error?: string }>('/api/gemini/models', { method: 'POST', body: JSON.stringify({ value }) }),
  testTelegram: (value?: string) => req<{ ok: boolean; username?: string; error?: string }>('/api/prerequisites/test-telegram', { method: 'POST', body: JSON.stringify({ value }) }),

  llamaStatus: () => req<import('./types').LlamaStatus>('/api/llama/status'),
  llamaModels: () => req<{ models: import('./types').LocalModel[]; downloads?: Record<string, import('./types').DownloadState> }>('/api/llama/models'),
  llamaStart: (body: { model_path?: string; ctx_size?: number; gpu_layers?: number }) =>
    req<import('./types').LlamaStatus>('/api/llama/start', { method: 'POST', body: JSON.stringify(body) }),
  llamaStop: () => req<import('./types').LlamaStatus>('/api/llama/stop', { method: 'POST' }),
  deleteLlamaModel: (path: string) =>
    req<{ deleted: string; path: string; freed_mb: number }>('/api/llama/models/delete', { method: 'POST', body: JSON.stringify({ path }) }),
  inspectHfModels: (query: string) =>
    req<{ repo_id: string; files: Array<{ filename: string; size_gb: number; ram_hint: string; url: string; installed: boolean }> }>(
      '/api/llama/hf/inspect',
      { method: 'POST', body: JSON.stringify({ query }) },
    ),
  downloadHfModel: (url: string, filename?: string) =>
    req<{ status: string; id: string; filename: string }>('/api/llama/hf/download', { method: 'POST', body: JSON.stringify({ url, filename }) }),

  listBots: () => req<{ bots: import('./types').Bot[] }>('/api/bots'),
  createBot: (body: Record<string, unknown>) => req<import('./types').Bot>('/api/bots', { method: 'POST', body: JSON.stringify(body) }),
  updateBot: (id: string, body: Record<string, unknown>) => req<import('./types').Bot>(`/api/bots/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  updateBotFile: (id: string, filename: string, content: string) =>
    req<import('./types').Bot>(`/api/bots/${id}/files/${filename}`, { method: 'PUT', body: JSON.stringify({ content }) }),
  duplicateBot: (id: string, name: string) => req<import('./types').Bot>(`/api/bots/${id}/duplicate`, { method: 'POST', body: JSON.stringify({ name }) }),
  deleteBot: (id: string) => req<{ deleted: string }>(`/api/bots/${id}`, { method: 'DELETE' }),

  listSessions: (botId?: string) => req<{ sessions: Array<Record<string, string>> }>(`/api/sessions${botId ? `?bot_id=${encodeURIComponent(botId)}` : ''}`),
  listMessages: (sid: string) => req<{ messages: Array<Record<string, unknown>> }>(`/api/sessions/${sid}/messages`),
  chat: (botId: string, message: string, sessionId?: string, policyOverride?: string) =>
    req<{ session_id: string; bot_id: string; text: string; model_used: string; provider: string; tool_calls: Array<Record<string, unknown>> }>(
      `/api/bots/${botId}/chat`,
      { method: 'POST', body: JSON.stringify({ message, session_id: sessionId, policy_override: policyOverride }) },
    ),

  listSwarms: () => req<{ runs: import('./types').SwarmRun[] }>('/api/swarm'),
  getSwarm: (id: string) => req<import('./types').SwarmRun>(`/api/swarm/${id}`),
  startSwarm: (body: { goal: string; coordinator_bot_id: string; worker_bot_ids?: string[] }) =>
    req<import('./types').SwarmRun>('/api/swarm', { method: 'POST', body: JSON.stringify(body) }),
  startLocalSwarm: (kind: string, arg = '') =>
    req<{ run: import('./types').SwarmRun }>('/api/swarm/local', {
      method: 'POST',
      body: JSON.stringify({ kind, arg }),
    }),
  stopSwarm: (id: string) => req<import('./types').SwarmRun>(`/api/swarm/${id}/stop`, { method: 'POST' }),
  listSwarmWorkflows: () => req<{ workflows: import('./types').SwarmWorkflow[] }>('/api/swarm/workflows'),
  getSwarmWorkflow: (id: string) => req<import('./types').SwarmWorkflow>(`/api/swarm/workflows/${id}`),
  createSwarmWorkflow: (body: {
    name: string;
    description?: string;
    coordinator_bot_id?: string;
    nodes?: import('./types').DagNode[];
    edges?: import('./types').DagEdge[];
    source_format?: string;
  }) => req<import('./types').SwarmWorkflow>('/api/swarm/workflows', { method: 'POST', body: JSON.stringify(body) }),
  updateSwarmWorkflow: (
    id: string,
    body: {
      name?: string;
      description?: string;
      coordinator_bot_id?: string;
      nodes?: import('./types').DagNode[];
      edges?: import('./types').DagEdge[];
    },
  ) => req<import('./types').SwarmWorkflow>(`/api/swarm/workflows/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteSwarmWorkflow: (id: string) => req<{ deleted: string }>(`/api/swarm/workflows/${id}`, { method: 'DELETE' }),
  duplicateSwarmWorkflow: (id: string, name?: string) =>
    req<import('./types').SwarmWorkflow>(`/api/swarm/workflows/${id}/duplicate`, {
      method: 'POST',
      body: JSON.stringify({ name: name || '' }),
    }),
  resetSwarmTemplate: (id: string) =>
    req<import('./types').SwarmWorkflow>(`/api/swarm/workflows/${id}/reset`, { method: 'POST' }),
  importN8nWorkflow: (body: { workflow: Record<string, unknown>; default_bot_id?: string; save?: boolean }) =>
    req<{
      name: string;
      description: string;
      coordinator_bot_id: string;
      nodes: import('./types').DagNode[];
      edges: import('./types').DagEdge[];
      suggested_cron: string;
      warnings: string[];
      workflow: import('./types').SwarmWorkflow | null;
    }>('/api/swarm/workflows/import-n8n', { method: 'POST', body: JSON.stringify(body) }),
  exportN8nWorkflow: (id: string) => req<Record<string, unknown>>(`/api/swarm/workflows/${id}/export-n8n`),
  runSwarmWorkflow: (id: string, goal = '') =>
    req<import('./types').SwarmRun>(`/api/swarm/workflows/${id}/run`, {
      method: 'POST',
      body: JSON.stringify({ goal }),
    }),
  updateSwarmTask: (
    runId: string,
    taskId: string,
    body: {
      worker_bot_id?: string;
      role?: string;
      instruction?: string;
      step_type?: string;
      tool_name?: string;
      tool_args?: Record<string, unknown>;
      model_policy?: string;
      condition_expr?: string;
    },
  ) =>
    req<import('./types').SwarmRun>(`/api/swarm/${runId}/tasks/${taskId}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  rerunSwarmFromTask: (runId: string, taskId: string) =>
    req<import('./types').SwarmRun>(`/api/swarm/${runId}/tasks/${taskId}/rerun`, { method: 'POST' }),

  listApprovals: (status?: string) => req<{ approvals: import('./types').ApprovalItem[] }>(`/api/approvals${status ? `?status=${status}` : ''}`),
  approve: (id: string) => req<import('./types').ApprovalItem>(`/api/approvals/${id}/approve`, { method: 'POST' }),
  deny: (id: string) => req<import('./types').ApprovalItem>(`/api/approvals/${id}/deny`, { method: 'POST' }),

  library: () => req<{ tools: import('./types').ToolItem[]; skills: import('./types').SkillItem[]; external_openclaw_download_enabled: boolean }>('/api/library'),
  previewImportSkill: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return req<{ slug: string; name: string; description: string; recommended_tools: string[]; warnings: string[]; content: string; body_preview: string }>(
      '/api/studio/import/skill/preview',
      { method: 'POST', body: fd },
    );
  },
  confirmImportSkill: (body: { slug: string; content: string; assign_bots: string[] }) =>
    req<import('./types').SkillItem>('/api/studio/import/skill/confirm', { method: 'POST', body: JSON.stringify(body) }),
  previewImportTool: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return req<{ tool_name: string; audit: { valid: boolean; has_tool_spec: boolean; has_run_fn: boolean; imports: string[]; warnings: string[] }; source_code: string }>(
      '/api/studio/import/tool/preview',
      { method: 'POST', body: fd },
    );
  },
  confirmImportTool: (body: { tool_name: string; source_code: string; assign_bots: string[] }) =>
    req<Record<string, unknown>>('/api/studio/import/tool/confirm', { method: 'POST', body: JSON.stringify(body) }),
  createGuidedSkill: (body: Record<string, unknown>) =>
    req<import('./types').SkillItem>('/api/studio/skills/create', { method: 'POST', body: JSON.stringify(body) }),
  draftSkillAi: (idea: string) =>
    req<{ name: string; description: string; triggers: string; recommended_tools: string[]; steps: string[]; examples: string }>(
      '/api/studio/skills/draft-ai',
      { method: 'POST', body: JSON.stringify({ idea }) },
    ),
  generateTool: (body: Record<string, unknown>) =>
    req<{ tool_name: string; audit: { valid: boolean; imports: string[]; warnings: string[] }; source_code: string }>(
      '/api/studio/tools/generate',
      { method: 'POST', body: JSON.stringify(body) },
    ),
  dryRunTool: (sourceCode: string, testArgs: Record<string, unknown>) =>
    req<{ ok: boolean; output?: string; error?: string }>('/api/studio/tools/dry-run', {
      method: 'POST',
      body: JSON.stringify({ source_code: sourceCode, test_args: testArgs }),
    }),
  deleteCustomSkill: (slug: string) => req(`/api/studio/skills/${slug}`, { method: 'DELETE' }),
  deleteCustomTool: (name: string) => req(`/api/studio/tools/${name}`, { method: 'DELETE' }),

  listMemories: (botId?: string, query = '') =>
    req<{ memories: import('./types').MemoryItem[] }>(
      `/api/memory?${botId ? `bot_id=${encodeURIComponent(botId)}&` : ''}query=${encodeURIComponent(query)}`,
    ),
  addMemory: (body: { bot_id: string; content: string; tags: string; importance: number }) =>
    req<import('./types').MemoryItem>('/api/memory', { method: 'POST', body: JSON.stringify(body) }),
  deleteMemory: (id: string) => req(`/api/memory/${id}`, { method: 'DELETE' }),

  listCron: (workflowId?: string) =>
    req<{ jobs: import('./types').CronJob[] }>(
      `/api/cron${workflowId ? `?workflow_id=${encodeURIComponent(workflowId)}` : ''}`,
    ),
  createCron: (body: {
    bot_id?: string;
    name: string;
    cron_expr: string;
    prompt?: string;
    target_type?: 'bot' | 'swarm_workflow';
    workflow_id?: string;
    enabled?: boolean;
  }) => req<import('./types').CronJob>('/api/cron', { method: 'POST', body: JSON.stringify(body) }),
  updateCron: (
    id: string,
    body: {
      name?: string;
      cron_expr?: string;
      bot_id?: string;
      prompt?: string;
      enabled?: boolean;
      target_type?: 'bot' | 'swarm_workflow';
      workflow_id?: string;
    },
  ) => req<import('./types').CronJob>(`/api/cron/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  toggleCron: (id: string, enabled: boolean) =>
    req<import('./types').CronJob>(`/api/cron/${id}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  runCron: (id: string) =>
    req<{ job_id: string; run_id?: string; result: string }>(`/api/cron/${id}/run`, { method: 'POST' }),
  deleteCron: (id: string) => req(`/api/cron/${id}`, { method: 'DELETE' }),

  getSettings: () =>
    req<{
      config: Record<string, unknown>;
      secrets: Record<string, { configured: boolean; preview: string }>;
      telegram: { running: boolean; username: string; error: string; allowed_user_ids: number[] };
      author: string;
      version: string;
    }>('/api/settings'),
  updateSettings: (body: { config?: Record<string, unknown>; secrets?: Record<string, string>; restart_telegram?: boolean }) =>
    req('/api/settings', { method: 'PUT', body: JSON.stringify(body) }),

  getServiceStatus: () =>
    req<{
      launch_agent: { installed: boolean; loaded: boolean; plist_path: string; label: string; warning?: string };
      caffeinate: { running: boolean; pid: number | null; keep_mac_awake: boolean; error?: string };
      voice: { whisper_found: boolean; ffmpeg_found: boolean; model_found: boolean; ready: boolean; model_path: string };
      gmail: { address: string; watcher_enabled: boolean; poll_minutes: number; app_password_configured: boolean };
    }>('/api/system/service'),
  setLaunchAgent: (enabled: boolean) =>
    req<{ installed: boolean; loaded: boolean; plist_path: string; label: string; warning?: string }>(
      '/api/system/launch-agent',
      { method: 'POST', body: JSON.stringify({ enabled }) },
    ),
  setCaffeinate: (enabled: boolean) =>
    req<{ running: boolean; pid: number | null; keep_mac_awake: boolean; error?: string }>(
      '/api/system/caffeinate',
      { method: 'POST', body: JSON.stringify({ enabled }) },
    ),
  testGmail: (address?: string, app_password?: string) =>
    req<{ ok: boolean; address?: string; inbox_count?: number; error?: string }>('/api/gmail/test', {
      method: 'POST',
      body: JSON.stringify({ address: address || '', app_password: app_password || '' }),
    }),

  getDoc: (slug: string) => req<{ slug: string; title: string; content: string }>(`/api/docs/${slug}`),

  listWorkspaces: () => req<{ workspaces: import('./types').Workspace[] }>('/api/workspaces'),
  createWorkspace: (body: {
    name: string;
    icon?: string;
    description?: string;
    brief?: string;
    default_bot_id?: string;
    bot_ids?: string[];
  }) => req<import('./types').Workspace>('/api/workspaces', { method: 'POST', body: JSON.stringify(body) }),
  updateWorkspace: (id: string, body: Record<string, unknown>) =>
    req<import('./types').Workspace>(`/api/workspaces/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteWorkspace: (id: string) => req<{ deleted: string }>(`/api/workspaces/${id}`, { method: 'DELETE' }),

  createFolder: (wsId: string, name: string) =>
    req<import('./types').WorkspaceFolder>(`/api/workspaces/${wsId}/folders`, {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  deleteFolder: (folderId: string) => req<{ deleted: string }>(`/api/folders/${folderId}`, { method: 'DELETE' }),

  createThread: (wsId: string, body: { title?: string; folder_id?: string }) =>
    req<import('./types').WorkspaceThread>(`/api/workspaces/${wsId}/threads`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateThread: (threadId: string, body: Record<string, unknown>) =>
    req<import('./types').WorkspaceThread>(`/api/threads/${threadId}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteThread: (threadId: string) => req<{ deleted: string }>(`/api/threads/${threadId}`, { method: 'DELETE' }),

  listThreadMessages: (threadId: string) =>
    req<{ messages: import('./types').WorkspaceMessage[] }>(`/api/threads/${threadId}/messages`),
  sendThreadMessage: (threadId: string, content: string, policyOverride?: string) =>
    req<{
      user_message: import('./types').WorkspaceMessage;
      replies: import('./types').WorkspaceMessage[];
      thread: import('./types').WorkspaceThread;
    }>(`/api/threads/${threadId}/messages`, {
      method: 'POST',
      body: JSON.stringify({ content, policy_override: policyOverride || null }),
    }),

  listKnowledge: (
    scopeType?: 'workspace' | 'bot' | 'global',
    scopeId?: string,
    includeGlobal = false,
  ) => {
    const qs = new URLSearchParams();
    if (scopeType) qs.set('scope_type', scopeType);
    if (scopeId) qs.set('scope_id', scopeId);
    if (includeGlobal) qs.set('include_global', 'true');
    const q = qs.toString();
    return req<{ docs: import('./types').KnowledgeDoc[] }>(`/api/knowledge${q ? `?${q}` : ''}`);
  },
  uploadKnowledge: (scopeType: 'workspace' | 'bot', scopeId: string, file: File, title = '') => {
    const fd = new FormData();
    fd.append('scope_type', scopeType);
    fd.append('scope_id', scopeId);
    if (title) fd.append('title', title);
    fd.append('file', file);
    return req<import('./types').KnowledgeDoc>('/api/knowledge/upload', { method: 'POST', body: fd });
  },
  addKnowledgeNote: (body: { scope_type: 'workspace' | 'bot'; scope_id: string; title: string; content: string }) =>
    req<import('./types').KnowledgeDoc>('/api/knowledge/note', { method: 'POST', body: JSON.stringify(body) }),
  importKnowledgeDrive: (body: { scope_type: 'workspace' | 'bot'; scope_id: string; file_id: string; title?: string }) =>
    req<import('./types').KnowledgeDoc>('/api/knowledge/import-gdrive', { method: 'POST', body: JSON.stringify(body) }),
  toggleKnowledgeDoc: (docId: string, enabled: boolean) =>
    req<import('./types').KnowledgeDoc>(`/api/knowledge/${docId}`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    }),
  deleteKnowledgeDoc: (docId: string) => req<{ deleted: string }>(`/api/knowledge/${docId}`, { method: 'DELETE' }),
  searchKnowledge: (
    query: string,
    workspaceId = '',
    botId = '',
    limit = 6,
    includeGlobal = true,
  ) => {
    const qs = new URLSearchParams({ query, limit: String(limit) });
    if (workspaceId) qs.set('workspace_id', workspaceId);
    if (botId) qs.set('bot_id', botId);
    if (!includeGlobal) qs.set('include_global', 'false');
    return req<{ hits: import('./types').KnowledgeHit[] }>(`/api/knowledge/search?${qs.toString()}`);
  },
};
