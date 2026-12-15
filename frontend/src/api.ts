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
  stopSwarm: (id: string) => req<import('./types').SwarmRun>(`/api/swarm/${id}/stop`, { method: 'POST' }),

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

  listCron: () => req<{ jobs: import('./types').CronJob[] }>('/api/cron'),
  createCron: (body: { bot_id: string; name: string; cron_expr: string; prompt: string }) =>
    req<import('./types').CronJob>('/api/cron', { method: 'POST', body: JSON.stringify(body) }),
  toggleCron: (id: string, enabled: boolean) =>
    req<import('./types').CronJob>(`/api/cron/${id}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  runCron: (id: string) => req(`/api/cron/${id}/run`, { method: 'POST' }),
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
};
