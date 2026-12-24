import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Rocket,
  Square,
  RefreshCw,
  MessageSquare,
  Plus,
  Save,
  Copy,
  Trash2,
  RotateCcw,
  Upload,
  Download,
  Clock,
  Play,
  GitBranch,
  Zap,
  X,
  Pause,
} from 'lucide-react';
import { api } from '../api';
import type {
  Bot,
  CronJob,
  DagEdge,
  DagNode,
  DagNodeType,
  SwarmRun,
  SwarmTask,
  SwarmWorkflow,
  ToolItem,
} from '../types';
import { DagCanvas, type NodeRunStatus } from './DagCanvas';

type SwarmTab = 'builder' | 'runs' | 'quick';

const CRON_PRESETS = [
  { label: 'Daily 8:00', expr: '0 8 * * *' },
  { label: 'Weekdays 9:00', expr: '0 9 * * 1-5' },
  { label: 'Every 6h', expr: '0 */6 * * *' },
  { label: 'Hourly', expr: '0 * * * *' },
];

const CONDITION_PRESETS = [
  'not_empty',
  'empty',
  'contains:linkedin.com/jobs/view/',
  'contains:ERROR',
  'regex:\\d+',
];

function computeAutoLayout(nodes: DagNode[], edges: DagEdge[]): DagNode[] {
  const ids = nodes.map((n) => n.id);
  const idSet = new Set(ids);
  const inDeg: Record<string, number> = {};
  const adj: Record<string, string[]> = {};
  for (const id of ids) {
    inDeg[id] = 0;
    adj[id] = [];
  }
  for (const e of edges) {
    if (idSet.has(e.source) && idSet.has(e.target)) {
      adj[e.source].push(e.target);
      inDeg[e.target] += 1;
    }
  }
  const layers: string[][] = [];
  let cur = ids.filter((id) => inDeg[id] === 0);
  const visited = new Set<string>();
  while (cur.length > 0) {
    layers.push(cur);
    cur.forEach((id) => visited.add(id));
    const nxt: string[] = [];
    const seen = new Set<string>();
    for (const u of cur) {
      for (const v of adj[u] || []) {
        inDeg[v] -= 1;
        if (inDeg[v] === 0 && !seen.has(v) && !visited.has(v)) {
          seen.add(v);
          nxt.push(v);
        }
      }
    }
    cur = nxt;
  }
  const remaining = ids.filter((id) => !visited.has(id));
  if (remaining.length) layers.push(remaining);

  const posMap: Record<string, { x: number; y: number }> = {};
  layers.forEach((layer, li) => {
    layer.forEach((nid, ri) => {
      posMap[nid] = { x: 60 + li * 290, y: 60 + ri * 170 };
    });
  });
  return nodes.map((n) => ({ ...n, position: posMap[n.id] || n.position }));
}

function fmtTime(iso?: string) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

export function SwarmPage({ wsTick }: { wsTick: number }) {
  const [tab, setTab] = useState<SwarmTab>('builder');
  const [bots, setBots] = useState<Bot[]>([]);
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [workflows, setWorkflows] = useState<SwarmWorkflow[]>([]);
  const [runs, setRuns] = useState<SwarmRun[]>([]);
  const [activeRun, setActiveRun] = useState<SwarmRun | null>(null);

  // Builder state
  const [activeWfId, setActiveWfId] = useState<string>('');
  const [wfName, setWfName] = useState('');
  const [wfDesc, setWfDesc] = useState('');
  const [wfCoord, setWfCoord] = useState('optimus');
  const [wfNodes, setWfNodes] = useState<DagNode[]>([]);
  const [wfEdges, setWfEdges] = useState<DagEdge[]>([]);
  const [wfDirty, setWfDirty] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [toolArgsDraft, setToolArgsDraft] = useState('{}');
  const [toolArgsError, setToolArgsError] = useState('');
  const [runGoalInput, setRunGoalInput] = useState('');

  // Schedule panel state (for active workflow)
  const [showSchedulePanel, setShowSchedulePanel] = useState(false);
  const [wfSchedules, setWfSchedules] = useState<CronJob[]>([]);
  const [newSchedName, setNewSchedName] = useState('');
  const [newSchedExpr, setNewSchedExpr] = useState('0 9 * * *');
  const [newSchedGoal, setNewSchedGoal] = useState('');
  const [editingSchedId, setEditingSchedId] = useState<string | null>(null);
  const [editSchedDraft, setEditSchedDraft] = useState({ name: '', cron_expr: '', prompt: '' });

  // n8n Import modal state
  const [showImportModal, setShowImportModal] = useState(false);
  const [importText, setImportText] = useState('');
  const [importBot, setImportBot] = useState('optimus');
  const [importResult, setImportResult] = useState<{ warnings: string[]; suggested_cron: string } | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Runs & Step Editor state
  const [runViewMode, setRunViewMode] = useState<'dag' | 'cards'>('dag');
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [taskDraft, setTaskDraft] = useState({
    worker_bot_id: 'optimus',
    role: '',
    instruction: '',
    step_type: 'agent',
    tool_name: '',
    tool_args_text: '{}',
    model_policy: '',
    condition_expr: '',
  });

  // Quick /swarm state
  const [quickGoal, setQuickGoal] = useState('');
  const [quickCoord, setQuickCoord] = useState('optimus');
  const [quickWorkers, setQuickWorkers] = useState<string[]>(['wheeljack', 'perceptor', 'bumblebee']);

  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const activeWf = useMemo(
    () => workflows.find((w) => w.id === activeWfId) || null,
    [workflows, activeWfId],
  );

  const selectedNode = useMemo(
    () => wfNodes.find((n) => n.id === selectedNodeId) || null,
    [wfNodes, selectedNodeId],
  );

  useEffect(() => {
    if (selectedNode) {
      setToolArgsDraft(JSON.stringify(selectedNode.tool_args || {}, null, 2));
      setToolArgsError('');
    }
  }, [selectedNodeId, activeWfId]);

  const applyWorkflowToEditor = (wf: SwarmWorkflow, preserveSelection = false) => {
    setActiveWfId(wf.id);
    setWfName(wf.name);
    setWfDesc(wf.description || '');
    setWfCoord(wf.coordinator_bot_id || 'optimus');
    setWfNodes(wf.nodes || []);
    setWfEdges(wf.edges || []);
    const nextSelectedId =
      preserveSelection && selectedNodeId && wf.nodes?.some((n) => n.id === selectedNodeId)
        ? selectedNodeId
        : wf.nodes?.[0]?.id || null;
    setSelectedNodeId(nextSelectedId);
    const targetNode = wf.nodes?.find((n) => n.id === nextSelectedId) || null;
    setToolArgsDraft(JSON.stringify(targetNode?.tool_args || {}, null, 2));
    setToolArgsError('');
    setWfDirty(false);
    setWfSchedules(wf.schedules || []);
  };

  const loadAll = async (pickRunId?: string, pickWfId?: string, reloadEditor = false) => {
    try {
      const [bRes, libRes, wfRes, sRes] = await Promise.all([
        api.listBots(),
        api.library(),
        api.listSwarmWorkflows(),
        api.listSwarms(),
      ]);
      setBots(bRes.bots);
      setTools(libRes.tools);
      setWorkflows(wfRes.workflows);
      setRuns(sRes.runs);

      const wfTargetId = pickWfId || activeWfId || wfRes.workflows[0]?.id;
      const wfTarget = wfRes.workflows.find((w) => w.id === wfTargetId);
      if (wfTarget && (reloadEditor || !activeWfId)) {
        applyWorkflowToEditor(wfTarget, reloadEditor && wfTarget.id === activeWfId);
      } else if (wfTarget) {
        setWfSchedules(wfTarget.schedules || []);
      }

      const targetRunId = pickRunId || activeRun?.id || sRes.runs[0]?.id;
      if (targetRunId) {
        const full = await api.getSwarm(targetRunId);
        setActiveRun(full);
      }
    } catch (err) {
      setError(`Failed to load swarms: ${err}`);
    }
  };

  useEffect(() => {
    loadAll();
  }, [wsTick]);

  // Sync taskDraft when selectedTaskId or activeRun changes
  const selectedTask: SwarmTask | null = useMemo(() => {
    if (!activeRun?.tasks?.length || !selectedTaskId) return null;
    return activeRun.tasks.find((t) => t.id === selectedTaskId) || null;
  }, [activeRun, selectedTaskId]);

  useEffect(() => {
    if (selectedTask) {
      setTaskDraft({
        worker_bot_id: selectedTask.worker_bot_id || 'optimus',
        role: selectedTask.role || '',
        instruction: selectedTask.instruction || '',
        step_type: String(selectedTask.step_type || 'agent'),
        tool_name: selectedTask.tool_name || '',
        tool_args_text: JSON.stringify(selectedTask.tool_args || {}, null, 2),
        model_policy: selectedTask.model_policy || '',
        condition_expr: selectedTask.condition_expr || '',
      });
    }
  }, [selectedTaskId, selectedTask?.id]);

  // ── Workflow Builder Handlers ─────────────────────────────────────────

  const flash = (msg: string) => {
    setError('');
    setNotice(msg);
    setTimeout(() => setNotice((cur) => (cur === msg ? '' : cur)), 4000);
  };

  const handleSelectWorkflow = (wf: SwarmWorkflow) => {
    applyWorkflowToEditor(wf);
    setShowSchedulePanel(false);
    setEditingSchedId(null);
  };

  const handleNewWorkflow = async () => {
    setBusy(true);
    setError('');
    try {
      const wf = await api.createSwarmWorkflow({
        name: `Custom Workflow ${workflows.filter((w) => !w.is_template).length + 1}`,
        description: 'New Swarm DAG workflow',
        coordinator_bot_id: bots[0]?.id || 'optimus',
      });
      await loadAll(undefined, wf.id, true);
      flash(`Created "${wf.name}".`);
    } catch (err) {
      setError(`Create failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveWorkflow = async (): Promise<boolean> => {
    if (!activeWfId) return false;
    if (toolArgsError) {
      setError(`Fix Tool Args JSON before saving: ${toolArgsError}`);
      return false;
    }
    setBusy(true);
    setError('');
    try {
      const updated = await api.updateSwarmWorkflow(activeWfId, {
        name: wfName.trim() || 'Untitled Workflow',
        description: wfDesc,
        coordinator_bot_id: wfCoord,
        nodes: wfNodes,
        edges: wfEdges,
      });
      setWfDirty(false);
      await loadAll(undefined, updated.id, false);
      flash(`Saved "${updated.name}".`);
      return true;
    } catch (err) {
      setError(`Save failed: ${err}`);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const handleDuplicateWorkflow = async () => {
    if (!activeWfId) return;
    setBusy(true);
    setError('');
    try {
      const dup = await api.duplicateSwarmWorkflow(activeWfId);
      await loadAll(undefined, dup.id, true);
      flash(`Duplicated as "${dup.name}".`);
    } catch (err) {
      setError(`Duplicate failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const handleResetTemplate = async () => {
    if (!activeWfId) return;
    setBusy(true);
    setError('');
    try {
      const reset = await api.resetSwarmTemplate(activeWfId);
      applyWorkflowToEditor(reset);
      await loadAll(undefined, reset.id, true);
      flash(`Template "${reset.name}" reset to default.`);
    } catch (err) {
      setError(`Reset failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteWorkflow = async () => {
    if (!activeWfId || activeWf?.is_template) return;
    setBusy(true);
    setError('');
    try {
      await api.deleteSwarmWorkflow(activeWfId);
      setActiveWfId('');
      setWfDirty(false);
      await loadAll(undefined, undefined, true);
      flash('Workflow deleted.');
    } catch (err) {
      setError(`Delete failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const handleRunWorkflow = async () => {
    if (!activeWfId) return;
    if (toolArgsError) {
      setError(`Fix Tool Args JSON before running: ${toolArgsError}`);
      return;
    }
    setBusy(true);
    setError('');
    try {
      if (wfDirty) {
        await api.updateSwarmWorkflow(activeWfId, {
          name: wfName.trim() || 'Untitled Workflow',
          description: wfDesc,
          coordinator_bot_id: wfCoord,
          nodes: wfNodes,
          edges: wfEdges,
        });
        setWfDirty(false);
      }
      const run = await api.runSwarmWorkflow(activeWfId, runGoalInput.trim());
      setRunGoalInput('');
      setTab('runs');
      await loadAll(run.id, activeWfId, false);
      flash(`Launched DAG run ${run.id}.`);
    } catch (err) {
      setError(`Run failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const handleExportN8n = async () => {
    if (!activeWfId) return;
    setError('');
    try {
      if (wfDirty) {
        const ok = await handleSaveWorkflow();
        if (!ok) return;
      }
      const json = await api.exportN8nWorkflow(activeWfId);
      const blob = new Blob([JSON.stringify(json, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${(wfName || 'swarm-workflow').toLowerCase().replace(/[^a-z0-9_-]+/g, '_')}.n8n.json`;
      a.click();
      URL.revokeObjectURL(url);
      flash('Exported n8n workflow JSON.');
    } catch (err) {
      setError(`Export failed: ${err}`);
    }
  };

  const handleImportN8n = async () => {
    setBusy(true);
    setError('');
    try {
      const parsed = JSON.parse(importText);
      const res = await api.importN8nWorkflow({
        workflow: parsed,
        default_bot_id: importBot,
        save: true,
      });
      setImportResult({ warnings: res.warnings || [], suggested_cron: res.suggested_cron || '' });
      if (res.workflow) {
        await loadAll(undefined, res.workflow.id, true);
        flash(`Imported "${res.workflow.name}" (${res.nodes.length} nodes).`);
        if (res.suggested_cron) {
          setNewSchedExpr(res.suggested_cron);
          setNewSchedName(`${res.workflow.name} Schedule`);
          setShowSchedulePanel(true);
        }
      }
      if (!res.warnings?.length && !res.suggested_cron) {
        setShowImportModal(false);
        setImportText('');
      }
    } catch (err) {
      setError(`n8n import failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setImportText(text);
    setImportResult(null);
  };

  const addNode = (type: DagNodeType) => {
    const id = `${type}_${Date.now().toString(36).slice(-4)}`;
    const maxX = wfNodes.reduce((m, n) => Math.max(m, n.position.x), 60);
    const labelMap: Record<DagNodeType, string> = {
      trigger: 'Trigger',
      agent: 'Agent Step',
      tool: 'Tool Step',
      condition: 'Condition (IF)',
      merge: 'Merge & Synthesize',
    };
    const newNode: DagNode = {
      id,
      label: labelMap[type],
      type,
      bot_id: wfCoord || 'optimus',
      instruction:
        type === 'condition'
          ? 'Check output condition.'
          : type === 'merge'
            ? 'Synthesize all upstream outputs for goal: {{goal}}'
            : 'Complete this step for: {{goal}}',
      tool_name: type === 'tool' ? tools[0]?.name || '' : '',
      tool_args: {},
      model_policy: '',
      condition_expr: type === 'condition' ? 'not_empty' : '',
      max_iterations: 6,
      position: { x: maxX + 260, y: 140 },
    };
    setWfNodes((prev) => [...prev, newNode]);
    setSelectedNodeId(id);
    setWfDirty(true);
  };

  const updateSelectedNode = (patch: Partial<DagNode>) => {
    if (!selectedNodeId) return;
    setWfNodes((prev) => prev.map((n) => (n.id === selectedNodeId ? { ...n, ...patch } : n)));
    if (patch.type && patch.type !== 'condition') {
      setWfEdges((prev) =>
        prev.map((e) =>
          e.source === selectedNodeId && e.condition
            ? { ...e, condition: '', label: '' }
            : e,
        ),
      );
    }
    setWfDirty(true);
  };

  const deleteSelectedNode = () => {
    if (!selectedNodeId) return;
    setWfNodes((prev) => prev.filter((n) => n.id !== selectedNodeId));
    setWfEdges((prev) => prev.filter((e) => e.source !== selectedNodeId && e.target !== selectedNodeId));
    setSelectedNodeId(null);
    setWfDirty(true);
  };

  const handleAutoLayout = () => {
    setWfNodes((prev) => computeAutoLayout(prev, wfEdges));
    setWfDirty(true);
  };

  // ── Workflow Schedule Handlers ────────────────────────────────────────

  const refreshWfSchedules = async (wfId: string) => {
    const res = await api.listCron(wfId);
    setWfSchedules(res.jobs);
  };

  const handleAddWfSchedule = async () => {
    if (!activeWfId || !newSchedExpr.trim()) return;
    setError('');
    try {
      await api.createCron({
        name: newSchedName.trim() || `${wfName} Schedule`,
        cron_expr: newSchedExpr.trim(),
        bot_id: wfCoord,
        prompt: newSchedGoal.trim(),
        target_type: 'swarm_workflow',
        workflow_id: activeWfId,
        enabled: true,
      });
      setNewSchedName('');
      setNewSchedGoal('');
      await refreshWfSchedules(activeWfId);
      await loadAll(undefined, activeWfId, false);
      flash('Workflow schedule created.');
    } catch (err) {
      setError(`Schedule error: ${err}`);
    }
  };

  const handleSaveWfScheduleEdit = async (jobId: string) => {
    setError('');
    try {
      await api.updateCron(jobId, {
        name: editSchedDraft.name,
        cron_expr: editSchedDraft.cron_expr,
        prompt: editSchedDraft.prompt,
      });
      setEditingSchedId(null);
      await refreshWfSchedules(activeWfId);
      await loadAll(undefined, activeWfId, false);
      flash('Schedule updated.');
    } catch (err) {
      setError(`Reschedule error: ${err}`);
    }
  };

  // ── Runs & Step Editor Handlers ───────────────────────────────────────

  const runDagNodes = useMemo<DagNode[]>(() => {
    if (activeRun?.dag?.nodes?.length) return activeRun.dag.nodes;
    return (activeRun?.tasks || []).map((t, idx) => ({
      id: t.node_id || t.id,
      label: t.role,
      type: (t.step_type as DagNodeType) || 'agent',
      bot_id: t.worker_bot_id,
      instruction: t.instruction,
      tool_name: t.tool_name || '',
      tool_args: t.tool_args || {},
      model_policy: t.model_policy || '',
      condition_expr: t.condition_expr || '',
      position: {
        x: t.position_x || 60 + (idx % 3) * 290,
        y: t.position_y || 60 + Math.floor(idx / 3) * 170,
      },
    }));
  }, [activeRun]);

  const runDagEdges = useMemo<DagEdge[]>(() => activeRun?.dag?.edges || [], [activeRun]);

  const taskStatusByNodeId = useMemo<Record<string, NodeRunStatus>>(() => {
    const m: Record<string, NodeRunStatus> = {};
    for (const t of activeRun?.tasks || []) {
      m[t.node_id || t.id] = { status: t.status, model_used: t.model_used, task_id: t.id };
    }
    return m;
  }, [activeRun]);

  const handleSelectRunNode = (nodeId: string | null) => {
    if (!nodeId || !activeRun?.tasks) {
      setSelectedTaskId(null);
      return;
    }
    const found = activeRun.tasks.find((t) => (t.node_id || t.id) === nodeId);
    setSelectedTaskId(found?.id || null);
  };

  const handleSaveRunStep = async (andRerun: boolean) => {
    if (!activeRun || !selectedTask) return;
    setBusy(true);
    setError('');
    try {
      let parsedArgs: Record<string, unknown> = {};
      if (taskDraft.tool_args_text.trim()) {
        const raw = JSON.parse(taskDraft.tool_args_text);
        if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
          throw new Error('Tool Args must be a JSON object.');
        }
        parsedArgs = raw as Record<string, unknown>;
      }
      await api.updateSwarmTask(activeRun.id, selectedTask.id, {
        worker_bot_id: taskDraft.worker_bot_id,
        role: taskDraft.role,
        instruction: taskDraft.instruction,
        step_type: taskDraft.step_type,
        tool_name: taskDraft.tool_name,
        tool_args: parsedArgs,
        model_policy: taskDraft.model_policy,
        condition_expr: taskDraft.condition_expr,
      });
      if (andRerun) {
        const updated = await api.rerunSwarmFromTask(activeRun.id, selectedTask.id);
        setActiveRun(updated);
        flash(`Saved & re-running from "${taskDraft.role}".`);
      } else {
        const updated = await api.getSwarm(activeRun.id);
        setActiveRun(updated);
        flash(`Saved step "${taskDraft.role}".`);
      }
      await loadAll(activeRun.id);
    } catch (err) {
      setError(`Step update failed: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  // ── Quick /swarm Handler ──────────────────────────────────────────────

  const handleQuickLaunch = async () => {
    if (!quickGoal.trim()) return;
    setBusy(true);
    setError('');
    try {
      const run = await api.startSwarm({
        goal: quickGoal.trim(),
        coordinator_bot_id: quickCoord,
        worker_bot_ids: quickWorkers.filter((id) => id !== quickCoord),
      });
      setQuickGoal('');
      setTab('runs');
      await loadAll(run.id);
    } catch (err) {
      setError(`Failed to launch swarm: ${err}`);
    } finally {
      setBusy(false);
    }
  };

  const toggleQuickWorker = (id: string) =>
    setQuickWorkers((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const customWorkflows = workflows.filter((w) => !w.is_template);
  const templateWorkflows = workflows.filter((w) => w.is_template);

  return (
    <div className="space-y-5 max-w-[1440px]">
      {/* Header + Tabs */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Swarm Command Center (/swarm)</h1>
          <p className="text-sm text-slate-400 mt-1">
            Build n8n-style DAG workflows, import/export n8n JSON, edit &amp; re-run steps, and attach cron schedules.
          </p>
        </div>

        <div className="flex items-center gap-1 rounded-xl bg-slate-900 border border-slate-800 p-1">
          <button
            onClick={() => setTab('builder')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
              tab === 'builder' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            <GitBranch className="w-3.5 h-3.5" /> Workflow DAG Builder
          </button>
          <button
            onClick={() => setTab('runs')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
              tab === 'runs' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            <Play className="w-3.5 h-3.5" /> Runs &amp; Step Editor ({runs.length})
          </button>
          <button
            onClick={() => setTab('quick')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
              tab === 'quick' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            <Zap className="w-3.5 h-3.5" /> Quick /swarm
          </button>
        </div>
      </div>

      {notice && (
        <div className="rounded-lg bg-emerald-950/50 border border-emerald-500/30 px-4 py-2 text-xs text-emerald-200">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-500/30 px-4 py-2 text-xs text-rose-200 flex justify-between items-center">
          <span>{error}</span>
          <button onClick={() => setError('')} className="text-rose-300 hover:text-white">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* ── TAB 1: WORKFLOW DAG BUILDER ────────────────────────────────── */}
      {tab === 'builder' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Workflow List */}
          <div className="lg:col-span-3 space-y-3">
            <div className="flex gap-2">
              <button
                onClick={handleNewWorkflow}
                disabled={busy}
                className="flex-1 px-2.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white flex items-center justify-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" /> New
              </button>
              <button
                onClick={() => {
                  setImportResult(null);
                  setShowImportModal(true);
                }}
                className="flex-1 px-2.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-semibold text-slate-200 flex items-center justify-center gap-1"
              >
                <Upload className="w-3.5 h-3.5" /> Import n8n
              </button>
            </div>

            <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-3 space-y-3 max-h-[680px] overflow-y-auto">
              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400 px-1 mb-1.5">
                  My Workflows ({customWorkflows.length})
                </div>
                {customWorkflows.length === 0 ? (
                  <p className="text-[11px] text-slate-500 px-1">No custom workflows yet. Create one, duplicate a template, or import n8n JSON.</p>
                ) : (
                  <div className="space-y-1.5">
                    {customWorkflows.map((wf) => (
                      <button
                        key={wf.id}
                        onClick={() => handleSelectWorkflow(wf)}
                        className={`w-full text-left p-2.5 rounded-lg border text-xs ${
                          activeWfId === wf.id
                            ? 'bg-indigo-950/50 border-indigo-500/70 text-white'
                            : 'bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-700'
                        }`}
                      >
                        <div className="font-semibold flex items-center justify-between gap-1">
                          <span className="truncate">{wf.name}</span>
                          {!!wf.schedules?.some((s) => s.enabled) && (
                            <Clock className="w-3 h-3 text-emerald-400 shrink-0" />
                          )}
                        </div>
                        <div className="text-[10px] text-slate-400 mt-0.5 flex items-center gap-2">
                          <span>{wf.nodes.length} nodes</span>
                          {wf.source_format === 'n8n' && (
                            <span className="px-1 rounded bg-orange-500/20 text-orange-300">n8n</span>
                          )}
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400 px-1 mb-1.5">
                  Starter Templates ({templateWorkflows.length})
                </div>
                <div className="space-y-1.5">
                  {templateWorkflows.map((wf) => (
                    <button
                      key={wf.id}
                      onClick={() => handleSelectWorkflow(wf)}
                      className={`w-full text-left p-2.5 rounded-lg border text-xs ${
                        activeWfId === wf.id
                          ? 'bg-indigo-950/50 border-indigo-500/70 text-white'
                          : 'bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-700'
                      }`}
                    >
                      <div className="font-semibold flex items-center justify-between gap-1">
                        <span className="truncate">{wf.name}</span>
                        {!!wf.schedules?.some((s) => s.enabled) && (
                          <Clock className="w-3 h-3 text-emerald-400 shrink-0" />
                        )}
                      </div>
                      <div className="text-[10px] text-slate-500 mt-0.5">
                        {wf.nodes.length} nodes · @{wf.coordinator_bot_id}
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>

          {/* Center Canvas + Top Toolbar */}
          <div className="lg:col-span-6 space-y-3">
            {activeWf ? (
              <>
                <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-3 space-y-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      value={wfName}
                      onChange={(e) => {
                        setWfName(e.target.value);
                        setWfDirty(true);
                      }}
                      className="flex-1 min-w-[180px] rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-sm font-semibold text-white"
                      placeholder="Workflow name"
                    />
                    <select
                      value={wfCoord}
                      onChange={(e) => {
                        setWfCoord(e.target.value);
                        setWfDirty(true);
                      }}
                      className="rounded-lg bg-slate-950 border border-slate-700 px-2 py-1.5 text-xs text-white"
                    >
                      {bots.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.avatar} @{b.id}
                        </option>
                      ))}
                    </select>
                    <button
                      onClick={handleSaveWorkflow}
                      disabled={busy}
                      className={`px-3 py-1.5 rounded-lg text-xs font-semibold text-white flex items-center gap-1 ${
                        wfDirty ? 'bg-indigo-600 hover:bg-indigo-500' : 'bg-slate-700 hover:bg-slate-600'
                      }`}
                    >
                      <Save className="w-3.5 h-3.5" /> {wfDirty ? 'Save*' : 'Save'}
                    </button>
                    <button
                      onClick={handleDuplicateWorkflow}
                      disabled={busy}
                      title="Duplicate"
                      className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200"
                    >
                      <Copy className="w-3.5 h-3.5" />
                    </button>
                    {activeWf.is_template ? (
                      <button
                        onClick={handleResetTemplate}
                        disabled={busy}
                        title="Reset template to default"
                        className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-300"
                      >
                        <RotateCcw className="w-3.5 h-3.5" />
                      </button>
                    ) : (
                      <button
                        onClick={handleDeleteWorkflow}
                        disabled={busy}
                        title="Delete workflow"
                        className="p-1.5 rounded-lg bg-slate-800 hover:bg-rose-900/60 text-rose-400"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                    <button
                      onClick={handleExportN8n}
                      title="Export n8n JSON"
                      className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1"
                    >
                      <Download className="w-3.5 h-3.5" /> n8n
                    </button>
                    <button
                      onClick={() => {
                        setShowSchedulePanel((v) => !v);
                        refreshWfSchedules(activeWfId);
                      }}
                      className={`px-2.5 py-1.5 rounded-lg text-xs flex items-center gap-1 border ${
                        showSchedulePanel
                          ? 'bg-emerald-600/25 border-emerald-500 text-emerald-200'
                          : 'bg-slate-800 border-slate-700 text-slate-200 hover:bg-slate-700'
                      }`}
                    >
                      <Clock className="w-3.5 h-3.5" /> Schedule ({wfSchedules.length})
                    </button>
                  </div>

                  <input
                    value={wfDesc}
                    onChange={(e) => {
                      setWfDesc(e.target.value);
                      setWfDirty(true);
                    }}
                    placeholder="Workflow description..."
                    className="w-full rounded-lg bg-slate-950/70 border border-slate-800 px-2.5 py-1 text-xs text-slate-300"
                  />

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[10px] uppercase tracking-wider text-slate-500 mr-1">Add:</span>
                      {(['trigger', 'agent', 'tool', 'condition', 'merge'] as DagNodeType[]).map((nt) => (
                        <button
                          key={nt}
                          onClick={() => addNode(nt)}
                          className="px-2 py-1 rounded bg-slate-950 hover:bg-slate-800 border border-slate-700 text-[11px] text-slate-200 capitalize"
                        >
                          + {nt}
                        </button>
                      ))}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <input
                        value={runGoalInput}
                        onChange={(e) => setRunGoalInput(e.target.value)}
                        placeholder="Goal / input (optional)"
                        className="w-40 rounded-lg bg-slate-950 border border-slate-700 px-2 py-1 text-xs text-white"
                      />
                      <button
                        onClick={handleRunWorkflow}
                        disabled={busy}
                        className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white flex items-center gap-1"
                      >
                        <Rocket className="w-3.5 h-3.5" /> Run
                      </button>
                    </div>
                  </div>
                </div>

                {/* Inline Schedule / Reschedule Panel */}
                {showSchedulePanel && (
                  <div className="rounded-xl bg-slate-900/90 border border-emerald-500/40 p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <div className="text-xs font-semibold text-emerald-300 flex items-center gap-1.5">
                        <Clock className="w-3.5 h-3.5" /> Schedule &amp; Reschedule: {wfName}
                      </div>
                      <button onClick={() => setShowSchedulePanel(false)} className="text-slate-400 hover:text-white">
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      <input
                        value={newSchedName}
                        onChange={(e) => setNewSchedName(e.target.value)}
                        placeholder="Schedule name"
                        className="rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-xs text-white"
                      />
                      <input
                        value={newSchedExpr}
                        onChange={(e) => setNewSchedExpr(e.target.value)}
                        placeholder="0 9 * * * (UTC)"
                        title="Cron expression (evaluated in UTC)"
                        className="rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-xs font-mono text-white"
                      />
                      <input
                        value={newSchedGoal}
                        onChange={(e) => setNewSchedGoal(e.target.value)}
                        placeholder="Goal / input"
                        className="rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-xs text-white"
                      />
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[10px] text-slate-500">UTC presets:</span>
                      {CRON_PRESETS.map((p) => (
                        <button
                          key={p.expr}
                          onClick={() => setNewSchedExpr(p.expr)}
                          className="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-[10px] text-slate-300 hover:border-emerald-500"
                        >
                          {p.label} ({p.expr})
                        </button>
                      ))}
                      <button
                        onClick={handleAddWfSchedule}
                        className="ml-auto px-3 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white"
                      >
                        + Add Schedule
                      </button>
                    </div>

                    {wfSchedules.length > 0 && (
                      <div className="space-y-2 pt-2 border-t border-slate-800">
                        {wfSchedules.map((sc) => (
                          <div key={sc.id} className="rounded-lg bg-slate-950 border border-slate-800 p-2.5 text-xs space-y-2">
                            {editingSchedId === sc.id ? (
                              <div className="space-y-2">
                                <div className="grid grid-cols-3 gap-2">
                                  <input
                                    value={editSchedDraft.name}
                                    onChange={(e) => setEditSchedDraft((d) => ({ ...d, name: e.target.value }))}
                                    className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-white"
                                  />
                                  <input
                                    value={editSchedDraft.cron_expr}
                                    onChange={(e) => setEditSchedDraft((d) => ({ ...d, cron_expr: e.target.value }))}
                                    className="rounded bg-slate-900 border border-slate-700 px-2 py-1 font-mono text-white"
                                  />
                                  <input
                                    value={editSchedDraft.prompt}
                                    onChange={(e) => setEditSchedDraft((d) => ({ ...d, prompt: e.target.value }))}
                                    placeholder="Goal / input"
                                    className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-white"
                                  />
                                </div>
                                <div className="flex gap-2">
                                  <button
                                    onClick={() => handleSaveWfScheduleEdit(sc.id)}
                                    className="px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold"
                                  >
                                    Save Schedule
                                  </button>
                                  <button
                                    onClick={() => setEditingSchedId(null)}
                                    className="px-2.5 py-1 rounded bg-slate-800 text-slate-300"
                                  >
                                    Cancel
                                  </button>
                                </div>
                              </div>
                            ) : (
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div>
                                  <span className="font-semibold text-white">{sc.name}</span>{' '}
                                  <span className="font-mono text-emerald-300">{sc.cron_expr}</span>
                                  <div className="text-[10px] text-slate-400">
                                    Next: {fmtTime(sc.next_run_at)} · Last: {fmtTime(sc.last_run_at)}
                                  </div>
                                </div>
                                <div className="flex items-center gap-1.5">
                                  <button
                                    onClick={async () => {
                                      setError('');
                                      try {
                                        const res = await api.runCron(sc.id);
                                        if (res.run_id) {
                                          setTab('runs');
                                          await loadAll(res.run_id, activeWfId, false);
                                          flash(`Triggered scheduled run ${res.run_id}.`);
                                        } else {
                                          await loadAll(undefined, activeWfId, false);
                                          flash('Scheduled workflow triggered.');
                                        }
                                      } catch (err) {
                                        setError(`Run schedule failed: ${err}`);
                                      }
                                    }}
                                    className="px-2 py-1 rounded bg-indigo-600/30 text-indigo-200 flex items-center gap-1"
                                  >
                                    <Play className="w-3 h-3" /> Run
                                  </button>
                                  <button
                                    onClick={() => {
                                      setEditingSchedId(sc.id);
                                      setEditSchedDraft({
                                        name: sc.name,
                                        cron_expr: sc.cron_expr,
                                        prompt: sc.prompt || '',
                                      });
                                    }}
                                    className="px-2 py-1 rounded bg-slate-800 text-slate-200"
                                  >
                                    Reschedule
                                  </button>
                                  <button
                                    onClick={async () => {
                                      setError('');
                                      try {
                                        await api.toggleCron(sc.id, !sc.enabled);
                                        await refreshWfSchedules(activeWfId);
                                        await loadAll(undefined, activeWfId, false);
                                        flash(sc.enabled ? 'Schedule paused.' : 'Schedule resumed.');
                                      } catch (err) {
                                        setError(`Toggle schedule failed: ${err}`);
                                      }
                                    }}
                                    className="px-2 py-1 rounded bg-slate-800 text-slate-300 flex items-center gap-1"
                                  >
                                    {sc.enabled ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" />}
                                    {sc.enabled ? 'Pause' : 'Resume'}
                                  </button>
                                  <button
                                    onClick={async () => {
                                      setError('');
                                      try {
                                        await api.deleteCron(sc.id);
                                        await refreshWfSchedules(activeWfId);
                                        await loadAll(undefined, activeWfId, false);
                                        flash('Schedule deleted.');
                                      } catch (err) {
                                        setError(`Delete schedule failed: ${err}`);
                                      }
                                    }}
                                    className="text-rose-400 px-1.5"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                <DagCanvas
                  nodes={wfNodes}
                  edges={wfEdges}
                  bots={bots}
                  editable
                  selectedNodeId={selectedNodeId}
                  onSelectNode={setSelectedNodeId}
                  onNodesChange={(n) => {
                    setWfNodes(n);
                    setWfDirty(true);
                  }}
                  onEdgesChange={(e) => {
                    setWfEdges(e);
                    setWfDirty(true);
                  }}
                  onAutoLayout={handleAutoLayout}
                />
              </>
            ) : (
              <div className="rounded-xl bg-slate-900/50 border border-slate-800 p-12 text-center text-slate-400 text-sm">
                Select or create a Swarm DAG workflow on the left.
              </div>
            )}
          </div>

          {/* Right Panel: Node Inspector */}
          <div className="lg:col-span-3">
            <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">Node Inspector</h3>
                {selectedNode && (
                  <button
                    onClick={deleteSelectedNode}
                    className="text-xs text-rose-400 hover:text-rose-300 flex items-center gap-1"
                  >
                    <Trash2 className="w-3.5 h-3.5" /> Delete
                  </button>
                )}
              </div>

              {selectedNode ? (
                <div className="space-y-2.5 text-xs">
                  <div>
                    <label className="text-slate-400 block mb-1">Node ID</label>
                    <div className="font-mono text-[11px] text-slate-300 bg-slate-950 border border-slate-800 rounded px-2 py-1">
                      {selectedNode.id}
                    </div>
                  </div>
                  <div>
                    <label className="text-slate-400 block mb-1">Label</label>
                    <input
                      value={selectedNode.label}
                      onChange={(e) => updateSelectedNode({ label: e.target.value })}
                      className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="text-slate-400 block mb-1">Type</label>
                      <select
                        value={selectedNode.type}
                        onChange={(e) => updateSelectedNode({ type: e.target.value as DagNodeType })}
                        className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                      >
                        <option value="trigger">trigger</option>
                        <option value="agent">agent</option>
                        <option value="tool">tool</option>
                        <option value="condition">condition</option>
                        <option value="merge">merge</option>
                      </select>
                    </div>
                    <div>
                      <label className="text-slate-400 block mb-1">Bot</label>
                      <select
                        value={selectedNode.bot_id}
                        onChange={(e) => updateSelectedNode({ bot_id: e.target.value })}
                        className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                      >
                        {bots.map((b) => (
                          <option key={b.id} value={b.id}>
                            @{b.id}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="text-slate-400 block mb-1">Model Policy</label>
                      <select
                        value={selectedNode.model_policy || ''}
                        onChange={(e) => updateSelectedNode({ model_policy: e.target.value })}
                        className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                      >
                        <option value="">Inherit Bot</option>
                        <option value="local">local</option>
                        <option value="gemini">gemini</option>
                        <option value="auto">auto</option>
                        <option value="fallback">fallback</option>
                      </select>
                    </div>
                    <div>
                      <label className="text-slate-400 block mb-1">Max Iters</label>
                      <input
                        type="number"
                        min={1}
                        max={20}
                        value={selectedNode.max_iterations || 6}
                        onChange={(e) => updateSelectedNode({ max_iterations: Number(e.target.value) || 6 })}
                        className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                      />
                    </div>
                  </div>

                  {selectedNode.type === 'tool' && (
                    <>
                      <div>
                        <label className="text-slate-400 block mb-1">Tool</label>
                        <select
                          value={selectedNode.tool_name}
                          onChange={(e) => updateSelectedNode({ tool_name: e.target.value })}
                          className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white font-mono"
                        >
                          <option value="">Select tool...</option>
                          {tools.map((t) => (
                            <option key={t.name} value={t.name}>
                              {t.name}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="text-slate-400 block mb-1">Tool Args (JSON)</label>
                        <textarea
                          rows={4}
                          value={toolArgsDraft}
                          onChange={(e) => {
                            const val = e.target.value;
                            setToolArgsDraft(val);
                            try {
                              const parsed = val.trim() ? JSON.parse(val) : {};
                              if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
                                setToolArgsError('');
                                updateSelectedNode({ tool_args: parsed });
                              } else {
                                setToolArgsError('Tool Args must be a JSON object.');
                              }
                            } catch (err) {
                              setToolArgsError(err instanceof Error ? err.message : 'Invalid JSON');
                            }
                          }}
                          className={`w-full rounded bg-slate-950 border p-2 font-mono text-[11px] text-cyan-200 ${
                            toolArgsError ? 'border-rose-500' : 'border-slate-700'
                          }`}
                        />
                        {toolArgsError && (
                          <p className="text-[10px] text-rose-400 mt-1">{toolArgsError}</p>
                        )}
                      </div>
                    </>
                  )}

                  {selectedNode.type === 'condition' && (
                    <div>
                      <label className="text-slate-400 block mb-1">Condition Expression</label>
                      <input
                        value={selectedNode.condition_expr}
                        onChange={(e) => updateSelectedNode({ condition_expr: e.target.value })}
                        placeholder="contains:..."
                        className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 font-mono text-violet-200"
                      />
                      <div className="flex flex-wrap gap-1 mt-1.5">
                        {CONDITION_PRESETS.map((p) => (
                          <button
                            key={p}
                            onClick={() => updateSelectedNode({ condition_expr: p })}
                            className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-[10px] font-mono text-slate-400 hover:text-violet-300"
                          >
                            {p}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  <div>
                    <label className="text-slate-400 block mb-1">Instruction / Prompt</label>
                    <textarea
                      rows={5}
                      value={selectedNode.instruction}
                      onChange={(e) => updateSelectedNode({ instruction: e.target.value })}
                      className="w-full rounded bg-slate-950 border border-slate-700 p-2 text-white"
                    />
                    <div className="flex flex-wrap gap-1 mt-1.5">
                      {['{{goal}}', '{{prev}}', '{{all_outputs}}'].map((tok) => (
                        <button
                          key={tok}
                          onClick={() =>
                            updateSelectedNode({
                              instruction: `${selectedNode.instruction}${selectedNode.instruction ? ' ' : ''}${tok}`,
                            })
                          }
                          className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-[10px] font-mono text-indigo-300 hover:border-indigo-500"
                        >
                          {tok}
                        </button>
                      ))}
                      {wfNodes
                        .filter((n) => n.id !== selectedNode.id)
                        .slice(0, 4)
                        .map((n) => (
                          <button
                            key={n.id}
                            onClick={() =>
                              updateSelectedNode({
                                instruction: `${selectedNode.instruction}${selectedNode.instruction ? ' ' : ''}{{node.${n.id}}}`,
                              })
                            }
                            className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-[10px] font-mono text-slate-400 hover:text-indigo-300"
                          >
                            {`{{node.${n.id}}}`}
                          </button>
                        ))}
                    </div>
                  </div>
                </div>
              ) : (
                <p className="text-xs text-slate-500">
                  Click any node on the DAG canvas to edit its bot, tool, condition, model policy, and prompt.
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ── TAB 2: RUNS & STEP EDITOR ──────────────────────────────────── */}
      {tab === 'runs' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Run History */}
          <div className="lg:col-span-3 space-y-2">
            <div className="flex items-center justify-between text-xs text-slate-400 px-1">
              <span>Swarm Runs</span>
              <button onClick={() => loadAll()} className="hover:text-white">
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="space-y-2 max-h-[720px] overflow-y-auto pr-1">
              {runs.map((r) => (
                <button
                  key={r.id}
                  onClick={() => {
                    setSelectedTaskId(null);
                    loadAll(r.id);
                  }}
                  className={`w-full text-left p-3 rounded-xl border ${
                    activeRun?.id === r.id
                      ? 'bg-indigo-950/40 border-indigo-500/60'
                      : 'bg-slate-900/70 border-slate-800 hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="font-mono text-slate-400 truncate">{r.id}</span>
                    <span
                      className={`px-1.5 py-0.5 rounded font-semibold uppercase text-[10px] ${
                        r.status === 'completed'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : r.status === 'running'
                            ? 'bg-amber-500/20 text-amber-300'
                            : r.status === 'failed'
                              ? 'bg-rose-500/20 text-rose-300'
                              : 'bg-slate-800 text-slate-300'
                      }`}
                    >
                      {r.status}
                    </span>
                  </div>
                  <div className="text-xs text-white font-medium mt-1 line-clamp-2">{r.goal}</div>
                  <div className="mt-1 flex items-center gap-1.5 text-[10px] text-slate-500">
                    <span>{r.workflow_id ? 'DAG Workflow' : 'Quick /swarm'}</span>
                    <span>· {r.source_channel}</span>
                  </div>
                </button>
              ))}
            </div>
          </div>

          {/* Active Run Viewer + Step Editor */}
          <div className="lg:col-span-9 space-y-4">
            {activeRun ? (
              <>
                <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4 space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="text-xs font-mono text-slate-400">
                        {activeRun.id} {activeRun.workflow_id ? `· ${activeRun.workflow_id}` : ''}
                      </div>
                      <h2 className="text-lg font-bold text-white mt-0.5">{activeRun.goal}</h2>
                    </div>
                    <div className="flex items-center gap-2">
                      <div className="flex rounded-lg bg-slate-950 border border-slate-800 p-0.5 text-[11px]">
                        <button
                          onClick={() => setRunViewMode('dag')}
                          className={`px-2.5 py-1 rounded ${
                            runViewMode === 'dag' ? 'bg-indigo-600 text-white' : 'text-slate-400'
                          }`}
                        >
                          DAG Graph
                        </button>
                        <button
                          onClick={() => setRunViewMode('cards')}
                          className={`px-2.5 py-1 rounded ${
                            runViewMode === 'cards' ? 'bg-indigo-600 text-white' : 'text-slate-400'
                          }`}
                        >
                          Step Cards
                        </button>
                      </div>
                      {activeRun.status === 'running' && (
                        <button
                          onClick={() =>
                            api
                              .stopSwarm(activeRun.id)
                              .then(() => {
                                flash('Swarm stopped.');
                                return loadAll(activeRun.id);
                              })
                              .catch((err) => setError(`Stop failed: ${err}`))
                          }
                          className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-semibold text-white flex items-center gap-1"
                        >
                          <Square className="w-3.5 h-3.5" /> Stop
                        </button>
                      )}
                    </div>
                  </div>

                  {runViewMode === 'dag' ? (
                    <DagCanvas
                      nodes={runDagNodes}
                      edges={runDagEdges}
                      bots={bots}
                      editable={false}
                      selectedNodeId={selectedTask ? selectedTask.node_id || selectedTask.id : null}
                      onSelectNode={handleSelectRunNode}
                      taskStatusByNodeId={taskStatusByNodeId}
                      heightClass="h-[360px]"
                    />
                  ) : (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {(activeRun.tasks || []).map((t) => (
                        <button
                          key={t.id}
                          onClick={() => setSelectedTaskId(t.id)}
                          className={`text-left rounded-lg bg-slate-950 border p-3 ${
                            selectedTaskId === t.id ? 'border-indigo-400' : 'border-slate-800 hover:border-slate-700'
                          }`}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="font-semibold text-indigo-300">@{t.worker_bot_id}</span>
                            <span className="text-slate-400 uppercase text-[10px]">{t.status}</span>
                          </div>
                          <div className="text-xs text-white font-medium mt-1">{t.role}</div>
                          <p className="text-[11px] text-slate-400 mt-1 line-clamp-2">{t.instruction}</p>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* Step Editor & Partial Re-Run Panel */}
                {selectedTask && (
                  <div className="rounded-xl bg-slate-900/90 border border-indigo-500/40 p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="text-xs font-semibold text-indigo-300">
                          Edit Step &amp; Re-run From Here: {selectedTask.role}
                        </div>
                        <div className="text-[10px] font-mono text-slate-400">
                          status: {selectedTask.status} {selectedTask.model_used ? `· model: ${selectedTask.model_used}` : ''}
                        </div>
                      </div>
                      <button onClick={() => setSelectedTaskId(null)} className="text-slate-400 hover:text-white">
                        <X className="w-4 h-4" />
                      </button>
                    </div>

                    {activeRun.status === 'running' && (
                      <div className="rounded bg-amber-950/50 border border-amber-500/40 px-3 py-1.5 text-[11px] text-amber-200">
                        This run is currently running. Click <strong>Stop</strong> above to edit or re-run steps.
                      </div>
                    )}

                    <div className="grid grid-cols-1 md:grid-cols-4 gap-2 text-xs">
                      <div>
                        <label className="text-slate-400 block mb-1">Bot</label>
                        <select
                          value={taskDraft.worker_bot_id}
                          onChange={(e) => setTaskDraft((d) => ({ ...d, worker_bot_id: e.target.value }))}
                          className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                        >
                          {bots.map((b) => (
                            <option key={b.id} value={b.id}>
                              @{b.id}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="text-slate-400 block mb-1">Role / Label</label>
                        <input
                          value={taskDraft.role}
                          onChange={(e) => setTaskDraft((d) => ({ ...d, role: e.target.value }))}
                          className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                        />
                      </div>
                      <div>
                        <label className="text-slate-400 block mb-1">Step Type</label>
                        <select
                          value={taskDraft.step_type}
                          onChange={(e) => setTaskDraft((d) => ({ ...d, step_type: e.target.value }))}
                          className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                        >
                          <option value="trigger">trigger</option>
                          <option value="agent">agent</option>
                          <option value="tool">tool</option>
                          <option value="condition">condition</option>
                          <option value="merge">merge</option>
                        </select>
                      </div>
                      <div>
                        <label className="text-slate-400 block mb-1">Model Policy</label>
                        <select
                          value={taskDraft.model_policy}
                          onChange={(e) => setTaskDraft((d) => ({ ...d, model_policy: e.target.value }))}
                          className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 text-white"
                        >
                          <option value="">Inherit</option>
                          <option value="local">local</option>
                          <option value="gemini">gemini</option>
                          <option value="auto">auto</option>
                          <option value="fallback">fallback</option>
                        </select>
                      </div>
                    </div>

                    {taskDraft.step_type === 'tool' && (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs">
                        <div>
                          <label className="text-slate-400 block mb-1">Tool</label>
                          <input
                            list="run-step-tools"
                            value={taskDraft.tool_name}
                            onChange={(e) => setTaskDraft((d) => ({ ...d, tool_name: e.target.value }))}
                            className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 font-mono text-white"
                          />
                          <datalist id="run-step-tools">
                            {tools.map((t) => (
                              <option key={t.name} value={t.name} />
                            ))}
                          </datalist>
                        </div>
                        <div>
                          <label className="text-slate-400 block mb-1">Tool Args (JSON)</label>
                          <textarea
                            rows={2}
                            value={taskDraft.tool_args_text}
                            onChange={(e) => setTaskDraft((d) => ({ ...d, tool_args_text: e.target.value }))}
                            className="w-full rounded bg-slate-950 border border-slate-700 p-2 font-mono text-[11px] text-cyan-200"
                          />
                        </div>
                      </div>
                    )}

                    {taskDraft.step_type === 'condition' && (
                      <div className="text-xs">
                        <label className="text-slate-400 block mb-1">Condition Expr</label>
                        <input
                          value={taskDraft.condition_expr}
                          onChange={(e) => setTaskDraft((d) => ({ ...d, condition_expr: e.target.value }))}
                          className="w-full rounded bg-slate-950 border border-slate-700 px-2 py-1.5 font-mono text-violet-200"
                        />
                      </div>
                    )}

                    <div className="text-xs">
                      <label className="text-slate-400 block mb-1">Instruction</label>
                      <textarea
                        rows={3}
                        value={taskDraft.instruction}
                        onChange={(e) => setTaskDraft((d) => ({ ...d, instruction: e.target.value }))}
                        className="w-full rounded bg-slate-950 border border-slate-700 p-2 text-white"
                      />
                    </div>

                    {selectedTask.result && (
                      <div className="rounded bg-slate-950 border border-slate-800 p-2.5 text-[11px] text-slate-300 max-h-36 overflow-y-auto whitespace-pre-wrap">
                        {selectedTask.result}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        disabled={busy || activeRun.status === 'running'}
                        onClick={() => handleSaveRunStep(false)}
                        className="px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-40 text-xs font-semibold text-white flex items-center gap-1"
                      >
                        <Save className="w-3.5 h-3.5" /> Save Step
                      </button>
                      <button
                        disabled={busy || activeRun.status === 'running'}
                        onClick={() => handleSaveRunStep(true)}
                        className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-semibold text-white flex items-center gap-1"
                      >
                        <Play className="w-3.5 h-3.5" /> Save &amp; Re-run From Here
                      </button>
                    </div>
                  </div>
                )}

                {/* Shared Swarm Board */}
                <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
                  <div className="flex items-center gap-2 text-sm font-semibold text-white">
                    <MessageSquare className="w-4 h-4 text-indigo-400" /> Shared Swarm Board
                  </div>
                  <div className="space-y-3 max-h-[380px] overflow-y-auto pr-1">
                    {(activeRun.messages || []).map((m) => (
                      <div key={m.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3">
                        <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                          <span className="font-mono text-indigo-300">
                            @{m.sender} · {m.kind}
                          </span>
                          <span>{new Date(m.created_at).toLocaleTimeString()}</span>
                        </div>
                        <pre className="whitespace-pre-wrap font-sans text-xs text-slate-200 leading-relaxed">
                          {m.content}
                        </pre>
                      </div>
                    ))}
                  </div>
                </div>
              </>
            ) : (
              <div className="rounded-xl bg-slate-900/50 border border-slate-800 p-12 text-center text-slate-400 text-sm">
                Launch a DAG workflow or /swarm mission to see live execution and edit steps here.
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── TAB 3: QUICK /SWARM ────────────────────────────────────────── */}
      {tab === 'quick' && (
        <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4 max-w-4xl">
          <textarea
            rows={3}
            value={quickGoal}
            onChange={(e) => setQuickGoal(e.target.value)}
            placeholder="Describe a mission for /swarm (e.g., Audit local repo security, research best practices, and draft a concise action plan)..."
            className="w-full rounded-lg bg-slate-950 border border-slate-700 p-3 text-sm text-white"
          />
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <span className="text-slate-400">Coordinator:</span>
              <select
                value={quickCoord}
                onChange={(e) => setQuickCoord(e.target.value)}
                className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white"
              >
                {bots.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.avatar} @{b.id}
                  </option>
                ))}
              </select>
              <span className="text-slate-400 ml-2">Workers:</span>
              {bots
                .filter((b) => b.id !== quickCoord)
                .map((b) => (
                  <button
                    key={b.id}
                    onClick={() => toggleQuickWorker(b.id)}
                    className={`px-2.5 py-1 rounded-md border ${
                      quickWorkers.includes(b.id)
                        ? 'bg-indigo-600/30 border-indigo-400 text-indigo-200'
                        : 'bg-slate-950 border-slate-800 text-slate-400'
                    }`}
                  >
                    {b.avatar} @{b.id}
                  </button>
                ))}
            </div>

            <button
              onClick={handleQuickLaunch}
              disabled={busy || !quickGoal.trim()}
              className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-sm font-semibold text-white flex items-center gap-2"
            >
              <Rocket className="w-4 h-4" />
              {busy ? 'Launching...' : 'Launch /swarm'}
            </button>
          </div>
        </div>
      )}

      {/* ── n8n Import Modal ───────────────────────────────────────────── */}
      {showImportModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="w-full max-w-2xl rounded-xl bg-slate-900 border border-slate-700 p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-white">Import n8n Workflow JSON</h3>
              <button onClick={() => setShowImportModal(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <input
                ref={fileInputRef}
                type="file"
                accept=".json,application/json"
                onChange={handleImportFile}
                className="text-slate-300"
              />
              <div className="ml-auto flex items-center gap-2">
                <span className="text-slate-400">Default Bot:</span>
                <select
                  value={importBot}
                  onChange={(e) => setImportBot(e.target.value)}
                  className="rounded bg-slate-950 border border-slate-700 px-2 py-1 text-white"
                >
                  {bots.map((b) => (
                    <option key={b.id} value={b.id}>
                      @{b.id}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <textarea
              rows={10}
              value={importText}
              onChange={(e) => setImportText(e.target.value)}
              placeholder='Paste n8n workflow JSON here (with "nodes" and "connections")...'
              className="w-full rounded-lg bg-slate-950 border border-slate-700 p-3 font-mono text-xs text-slate-200"
            />
            {importResult && (
              <div className="rounded-lg bg-slate-950 border border-amber-500/40 p-3 text-xs space-y-1">
                {importResult.suggested_cron && (
                  <div className="text-emerald-300">
                    Detected schedule cron: <span className="font-mono">{importResult.suggested_cron}</span> (pre-filled in Schedule panel!)
                  </div>
                )}
                {importResult.warnings.map((w, i) => (
                  <div key={i} className="text-amber-300">
                    • {w}
                  </div>
                ))}
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setShowImportModal(false)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 text-xs text-slate-200"
              >
                Close
              </button>
              <button
                onClick={handleImportN8n}
                disabled={busy || !importText.trim()}
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-semibold text-white"
              >
                {busy ? 'Importing...' : 'Import & Open in Builder'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
