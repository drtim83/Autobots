import { useEffect, useState } from 'react';
import { Database, Clock, Plus, Trash2, Play, Search, Pencil } from 'lucide-react';
import { api } from '../api';
import type { Bot, CronJob, MemoryItem, SwarmWorkflow } from '../types';

const CRON_PRESETS = [
  { label: 'Daily 8:00', expr: '0 8 * * *' },
  { label: 'Weekdays 9:00', expr: '0 9 * * 1-5' },
  { label: 'Every 6h', expr: '0 */6 * * *' },
  { label: 'Hourly', expr: '0 * * * *' },
];

function fmtTime(iso?: string) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

export function MemoryCronPage({ wsTick = 0 }: { wsTick?: number }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [workflows, setWorkflows] = useState<SwarmWorkflow[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [jobs, setJobs] = useState<CronJob[]>([]);

  const [memQuery, setMemQuery] = useState('');
  const [memBot, setMemBot] = useState('shared');
  const [memContent, setMemContent] = useState('');
  const [memTags, setMemTags] = useState('');

  const [cronTargetType, setCronTargetType] = useState<'bot' | 'swarm_workflow'>('bot');
  const [cronBot, setCronBot] = useState('bumblebee');
  const [cronWorkflowId, setCronWorkflowId] = useState('');
  const [cronName, setCronName] = useState('');
  const [cronExpr, setCronExpr] = useState('0 9 * * *');
  const [cronPrompt, setCronPrompt] = useState('');

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<{
    name: string;
    cron_expr: string;
    target_type: 'bot' | 'swarm_workflow';
    bot_id: string;
    workflow_id: string;
    prompt: string;
    enabled: boolean;
  }>({
    name: '',
    cron_expr: '0 9 * * *',
    target_type: 'bot',
    bot_id: 'optimus',
    workflow_id: '',
    prompt: '',
    enabled: true,
  });

  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const load = async () => {
    try {
      const [bRes, wfRes, mRes, cRes] = await Promise.all([
        api.listBots(),
        api.listSwarmWorkflows(),
        api.listMemories(undefined, memQuery),
        api.listCron(),
      ]);
      setBots(bRes.bots);
      setWorkflows(wfRes.workflows);
      if (!cronWorkflowId && wfRes.workflows[0]?.id) {
        setCronWorkflowId(wfRes.workflows[0].id);
      }
      setMemories(mRes.memories);
      setJobs(cRes.jobs);
    } catch (err) {
      setError(`Failed to load: ${err}`);
    }
  };

  useEffect(() => {
    load();
  }, [wsTick]);

  const handleAddMemory = async () => {
    if (!memContent.trim()) return;
    setError('');
    try {
      await api.addMemory({ bot_id: memBot, content: memContent.trim(), tags: memTags, importance: 7 });
      setMemContent('');
      setMemTags('');
      setNotice('Memory saved.');
      await load();
    } catch (err) {
      setError(`Failed to save memory: ${err}`);
    }
  };

  const handleAddCron = async () => {
    if (!cronName.trim()) return;
    if (cronTargetType === 'bot' && !cronPrompt.trim()) return;
    if (cronTargetType === 'swarm_workflow' && !cronWorkflowId) return;
    setError('');
    try {
      const wfBotId =
        workflows.find((w) => w.id === cronWorkflowId)?.coordinator_bot_id || 'optimus';
      await api.createCron({
        target_type: cronTargetType,
        bot_id: cronTargetType === 'swarm_workflow' ? wfBotId : cronBot,
        workflow_id: cronTargetType === 'swarm_workflow' ? cronWorkflowId : '',
        name: cronName,
        cron_expr: cronExpr,
        prompt: cronPrompt,
        enabled: true,
      });
      setCronName('');
      setCronPrompt('');
      setNotice('Cron job scheduled.');
      await load();
    } catch (err) {
      setError(`Cron error: ${err}`);
    }
  };

  const startEditJob = (j: CronJob) => {
    setEditingId(j.id);
    setEditDraft({
      name: j.name,
      cron_expr: j.cron_expr,
      target_type: j.target_type === 'swarm_workflow' ? 'swarm_workflow' : 'bot',
      bot_id: j.bot_id || 'optimus',
      workflow_id: j.workflow_id || workflows[0]?.id || '',
      prompt: j.prompt || '',
      enabled: Boolean(j.enabled),
    });
  };

  const handleSaveEditJob = async (jobId: string) => {
    setError('');
    try {
      const wfBotId =
        workflows.find((w) => w.id === editDraft.workflow_id)?.coordinator_bot_id ||
        editDraft.bot_id ||
        'optimus';
      await api.updateCron(jobId, {
        name: editDraft.name,
        cron_expr: editDraft.cron_expr,
        target_type: editDraft.target_type,
        bot_id: editDraft.target_type === 'swarm_workflow' ? wfBotId : editDraft.bot_id,
        workflow_id: editDraft.target_type === 'swarm_workflow' ? editDraft.workflow_id : '',
        prompt: editDraft.prompt,
        enabled: editDraft.enabled,
      });
      setEditingId(null);
      setNotice('Cron job rescheduled & saved.');
      await load();
    } catch (err) {
      setError(`Reschedule error: ${err}`);
    }
  };

  const handleRunCron = async (id: string) => {
    setError('');
    setNotice('Running cron job...');
    try {
      await api.runCron(id);
      setNotice('Cron job triggered.');
      await load();
    } catch (err) {
      setNotice('');
      setError(`Cron run failed: ${err}`);
    }
  };

  const wfName = (id?: string) => workflows.find((w) => w.id === id)?.name || id || 'Workflow';

  return (
    <div className="space-y-6 max-w-6xl">
      <div>
        <h1 className="text-2xl font-bold text-white">Persistent Memory (FTS5) &amp; Cron Scheduler</h1>
        <p className="text-sm text-slate-400 mt-1">
          Hermes-inspired SQLite FTS5 memory recall and scheduled Bot or Swarm DAG workflows with rescheduling.
        </p>
      </div>

      {notice && (
        <div className="rounded-lg bg-emerald-950/50 border border-emerald-500/30 px-4 py-2 text-xs text-emerald-200">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-500/30 px-4 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Memory */}
        <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
          <div className="flex items-center gap-2 font-semibold text-white">
            <Database className="w-4 h-4 text-indigo-400" /> Persistent Memories ({memories.length})
          </div>
          <div className="flex gap-2">
            <input
              value={memQuery}
              onChange={(e) => setMemQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && load()}
              placeholder="Search FTS5 memories..."
              className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
            />
            <button
              onClick={load}
              className="px-3 py-1.5 rounded-lg bg-slate-800 text-xs text-slate-200 flex items-center gap-1"
            >
              <Search className="w-3.5 h-3.5" /> Search
            </button>
          </div>

          <div className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-2">
            <div className="flex gap-2">
              <select
                value={memBot}
                onChange={(e) => setMemBot(e.target.value)}
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-xs text-white"
              >
                <option value="shared">shared (all bots)</option>
                {bots.map((b) => (
                  <option key={b.id} value={b.id}>@{b.id}</option>
                ))}
              </select>
              <input
                value={memTags}
                onChange={(e) => setMemTags(e.target.value)}
                placeholder="tags (comma-separated)"
                className="flex-1 rounded bg-slate-900 border border-slate-700 px-2 py-1 text-xs text-white"
              />
            </div>
            <div className="flex gap-2">
              <input
                value={memContent}
                onChange={(e) => setMemContent(e.target.value)}
                placeholder="Add a durable memory..."
                className="flex-1 rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white"
              />
              <button
                onClick={handleAddMemory}
                className="px-3 py-1.5 rounded bg-indigo-600 text-xs font-semibold text-white flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" /> Add
              </button>
            </div>
          </div>

          <div className="space-y-2 max-h-96 overflow-y-auto">
            {memories.map((m) => (
              <div key={m.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3 flex justify-between gap-3">
                <div className="text-xs">
                  <div className="text-[11px] font-mono text-indigo-300">
                    @{m.bot_id} {m.tags ? `· ${m.tags}` : ''}
                  </div>
                  <div className="text-slate-200 mt-1">{m.content}</div>
                </div>
                <button
                  onClick={() => api.deleteMemory(m.id).then(load)}
                  className="text-rose-400 hover:text-rose-300 shrink-0"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        </div>

        {/* Cron */}
        <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
          <div className="flex items-center gap-2 font-semibold text-white">
            <Clock className="w-4 h-4 text-emerald-400" /> Scheduled Cron Jobs ({jobs.length})
          </div>

          <div className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-2">
            <div className="flex gap-1.5 text-xs">
              <button
                onClick={() => setCronTargetType('bot')}
                className={`px-2.5 py-1 rounded ${
                  cronTargetType === 'bot' ? 'bg-indigo-600 text-white' : 'bg-slate-900 text-slate-400'
                }`}
              >
                Single Bot
              </button>
              <button
                onClick={() => setCronTargetType('swarm_workflow')}
                className={`px-2.5 py-1 rounded ${
                  cronTargetType === 'swarm_workflow' ? 'bg-emerald-600 text-white' : 'bg-slate-900 text-slate-400'
                }`}
              >
                Swarm DAG Workflow
              </button>
            </div>

            <div className="grid grid-cols-3 gap-2">
              {cronTargetType === 'bot' ? (
                <select
                  value={cronBot}
                  onChange={(e) => setCronBot(e.target.value)}
                  className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs text-white"
                >
                  {bots.map((b) => (
                    <option key={b.id} value={b.id}>@{b.id}</option>
                  ))}
                </select>
              ) : (
                <select
                  value={cronWorkflowId}
                  onChange={(e) => setCronWorkflowId(e.target.value)}
                  className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs text-white"
                >
                  {workflows.map((w) => (
                    <option key={w.id} value={w.id}>{w.name}</option>
                  ))}
                </select>
              )}
              <input
                value={cronName}
                onChange={(e) => setCronName(e.target.value)}
                placeholder="Job name"
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs text-white"
              />
              <input
                value={cronExpr}
                onChange={(e) => setCronExpr(e.target.value)}
                placeholder="0 9 * * * (UTC)"
                title="Cron expression (evaluated in UTC)"
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs font-mono text-white"
              />
            </div>

            <div className="flex flex-wrap items-center gap-1">
              <span className="text-[10px] text-slate-500 mr-1">UTC presets:</span>
              {CRON_PRESETS.map((p) => (
                <button
                  key={p.expr}
                  onClick={() => setCronExpr(p.expr)}
                  className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-[10px] text-slate-400 hover:text-emerald-300"
                >
                  {p.label}
                </button>
              ))}
            </div>

            <div className="flex gap-2">
              <input
                value={cronPrompt}
                onChange={(e) => setCronPrompt(e.target.value)}
                placeholder={
                  cronTargetType === 'swarm_workflow'
                    ? 'Workflow goal / input (optional)...'
                    : 'Instruction prompt when triggered...'
                }
                className="flex-1 rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white"
              />
              <button
                onClick={handleAddCron}
                className="px-3 py-1.5 rounded bg-emerald-600 text-xs font-semibold text-white flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" /> Schedule
              </button>
            </div>
          </div>

          <div className="space-y-2 max-h-96 overflow-y-auto">
            {jobs.map((j) => (
              <div key={j.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-2">
                {editingId === j.id ? (
                  <div className="space-y-2 text-xs">
                    <div className="flex gap-1.5">
                      <button
                        onClick={() => setEditDraft((d) => ({ ...d, target_type: 'bot' }))}
                        className={`px-2 py-0.5 rounded ${
                          editDraft.target_type === 'bot' ? 'bg-indigo-600 text-white' : 'bg-slate-900 text-slate-400'
                        }`}
                      >
                        Single Bot
                      </button>
                      <button
                        onClick={() => setEditDraft((d) => ({ ...d, target_type: 'swarm_workflow' }))}
                        className={`px-2 py-0.5 rounded ${
                          editDraft.target_type === 'swarm_workflow' ? 'bg-emerald-600 text-white' : 'bg-slate-900 text-slate-400'
                        }`}
                      >
                        Swarm DAG
                      </button>
                    </div>
                    <div className="grid grid-cols-3 gap-2">
                      {editDraft.target_type === 'bot' ? (
                        <select
                          value={editDraft.bot_id}
                          onChange={(e) => setEditDraft((d) => ({ ...d, bot_id: e.target.value }))}
                          className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-white"
                        >
                          {bots.map((b) => (
                            <option key={b.id} value={b.id}>@{b.id}</option>
                          ))}
                        </select>
                      ) : (
                        <select
                          value={editDraft.workflow_id}
                          onChange={(e) => setEditDraft((d) => ({ ...d, workflow_id: e.target.value }))}
                          className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-white"
                        >
                          {workflows.map((w) => (
                            <option key={w.id} value={w.id}>{w.name}</option>
                          ))}
                        </select>
                      )}
                      <input
                        value={editDraft.name}
                        onChange={(e) => setEditDraft((d) => ({ ...d, name: e.target.value }))}
                        className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-white"
                      />
                      <input
                        value={editDraft.cron_expr}
                        onChange={(e) => setEditDraft((d) => ({ ...d, cron_expr: e.target.value }))}
                        placeholder="0 9 * * * (UTC)"
                        title="Cron expression (evaluated in UTC)"
                        className="rounded bg-slate-900 border border-slate-700 px-2 py-1 font-mono text-white"
                      />
                    </div>
                    <div className="flex flex-wrap items-center gap-1">
                      <span className="text-[10px] text-slate-500 mr-1">UTC presets:</span>
                      {CRON_PRESETS.map((p) => (
                        <button
                          key={p.expr}
                          onClick={() => setEditDraft((d) => ({ ...d, cron_expr: p.expr }))}
                          className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-[10px] text-slate-400 hover:text-emerald-300"
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                    <input
                      value={editDraft.prompt}
                      onChange={(e) => setEditDraft((d) => ({ ...d, prompt: e.target.value }))}
                      placeholder="Prompt or workflow goal..."
                      className="w-full rounded bg-slate-900 border border-slate-700 px-2 py-1 text-white"
                    />
                    <div className="flex items-center gap-2">
                      <label className="flex items-center gap-1.5 text-slate-300">
                        <input
                          type="checkbox"
                          checked={editDraft.enabled}
                          onChange={(e) => setEditDraft((d) => ({ ...d, enabled: e.target.checked }))}
                        />
                        Enabled
                      </label>
                      <button
                        onClick={() => handleSaveEditJob(j.id)}
                        className="ml-auto px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold"
                      >
                        Save
                      </button>
                      <button
                        onClick={() => setEditingId(null)}
                        className="px-2.5 py-1 rounded bg-slate-800 text-slate-300"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="flex justify-between items-center text-xs gap-2">
                      <span className="font-semibold text-white">
                        {j.name}{' '}
                        {j.target_type === 'swarm_workflow' ? (
                          <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 font-normal text-[10px]">
                            DAG: {wfName(j.workflow_id)}
                          </span>
                        ) : (
                          <span className="font-mono text-indigo-300">(@{j.bot_id})</span>
                        )}
                      </span>
                      <span className="font-mono text-slate-400 shrink-0">{j.cron_expr}</span>
                    </div>
                    {j.prompt && <p className="text-xs text-slate-400">{j.prompt}</p>}
                    <div className="text-[10px] text-slate-500">
                      Next: {fmtTime(j.next_run_at)} · Last: {fmtTime(j.last_run_at)}
                    </div>
                    <div className="flex items-center gap-2 pt-1">
                      <button
                        onClick={() => handleRunCron(j.id)}
                        className="text-xs px-2 py-1 rounded bg-indigo-600/30 text-indigo-200 flex items-center gap-1"
                      >
                        <Play className="w-3 h-3" /> Run Now
                      </button>
                      <button
                        onClick={() => startEditJob(j)}
                        className="text-xs px-2 py-1 rounded bg-slate-800 text-slate-200 flex items-center gap-1"
                      >
                        <Pencil className="w-3 h-3" /> Edit / Reschedule
                      </button>
                      <button
                        onClick={() => api.toggleCron(j.id, !j.enabled).then(load)}
                        className="text-xs px-2 py-1 rounded bg-slate-800 text-slate-300"
                      >
                        {j.enabled ? 'Pause' : 'Resume'}
                      </button>
                      <button
                        onClick={() => api.deleteCron(j.id).then(load)}
                        className="text-xs text-rose-400 ml-auto"
                      >
                        Delete
                      </button>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
