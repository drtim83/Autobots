import { useEffect, useState } from 'react';
import {
  Wrench,
  BookOpen,
  Upload,
  Sparkles,
  Play,
  CheckCircle2,
  AlertTriangle,
  Trash2,
  Plus,
  ShieldCheck,
} from 'lucide-react';
import { api } from '../api';
import type { Bot, SkillItem, ToolItem } from '../types';

type StudioTab = 'library' | 'import' | 'create-skill' | 'create-tool';

export function LibraryStudioPage() {
  const [tab, setTab] = useState<StudioTab>('library');
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [inspectSkill, setInspectSkill] = useState<SkillItem | null>(null);
  const [notice, setNotice] = useState('');

  // Manual Import State
  const [skillPreview, setSkillPreview] = useState<{
    slug: string;
    name: string;
    description: string;
    warnings: string[];
    content: string;
    body_preview: string;
  } | null>(null);
  const [toolPreview, setToolPreview] = useState<{
    tool_name: string;
    audit: { valid: boolean; has_tool_spec: boolean; has_run_fn: boolean; imports: string[]; warnings: string[] };
    source_code: string;
  } | null>(null);
  const [importAssignBots, setImportAssignBots] = useState<string[]>([]);

  // Guided Skill Creator State
  const [skIdea, setSkIdea] = useState('');
  const [skName, setSkName] = useState('');
  const [skDesc, setSkDesc] = useState('');
  const [skTriggers, setSkTriggers] = useState('');
  const [skTools, setSkTools] = useState<string[]>(['memory_recall']);
  const [skSteps, setSkSteps] = useState<string[]>(['Gather context and check memory', 'Execute primary workflow', 'Summarize clear next steps']);
  const [skExamples, setSkExamples] = useState('');
  const [skAssignBots, setSkAssignBots] = useState<string[]>(['optimus']);
  const [draftingAi, setDraftingAi] = useState(false);

  // Guided Tool Creator State
  const [tlName, setTlName] = useState('my_custom_tool');
  const [tlDesc, setTlDesc] = useState('Describe what this tool does');
  const [tlKind, setTlKind] = useState<'python' | 'cli' | 'http'>('python');
  const [tlRisk, setTlRisk] = useState<'safe' | 'requires_approval'>('requires_approval');
  const [tlParams, setTlParams] = useState<Array<{ name: string; type: string; description: string; required: boolean }>>([
    { name: 'input', type: 'string', description: 'Input text', required: true },
  ]);
  const [tlCliCmd, setTlCliCmd] = useState('echo {input}');
  const [tlHttpUrl, setTlHttpUrl] = useState('https://httpbin.org/get');
  const [tlHttpMethod, setTlHttpMethod] = useState('GET');
  const [tlPyBody, setTlPyBody] = useState('text = str(args.get("input", ""))\nreturn f"Processed: {text.upper()}"');
  const [tlGeneratedCode, setTlGeneratedCode] = useState('');
  const [tlTestArgsJson, setTlTestArgsJson] = useState('{"input": "hello autobots"}');
  const [tlDryRunOut, setTlDryRunOut] = useState<string | null>(null);
  const [tlAssignBots, setTlAssignBots] = useState<string[]>(['wheeljack']);

  const load = async () => {
    const [lRes, bRes] = await Promise.all([api.library(), api.listBots()]);
    setTools(lRes.tools);
    setSkills(lRes.skills);
    setBots(bRes.bots);
  };

  useEffect(() => {
    load();
  }, []);

  const toggleArr = (arr: string[], v: string) =>
    arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v];

  const handleSkillFile = async (f: File) => {
    try {
      const prev = await api.previewImportSkill(f);
      setSkillPreview(prev);
      setNotice('');
    } catch (err) {
      setNotice(`Skill import preview failed: ${err}`);
    }
  };

  const handleToolFile = async (f: File) => {
    try {
      const prev = await api.previewImportTool(f);
      setToolPreview(prev);
      setNotice('');
    } catch (err) {
      setNotice(`Tool import preview failed: ${err}`);
    }
  };

  const handleConfirmSkillImport = async () => {
    if (!skillPreview) return;
    try {
      await api.confirmImportSkill({
        slug: skillPreview.slug,
        content: skillPreview.content,
        assign_bots: importAssignBots,
      });
      setSkillPreview(null);
      setNotice('Custom skill imported locally!');
      await load();
    } catch (err) {
      setNotice(`Skill import failed: ${err}`);
    }
  };

  const handleConfirmToolImport = async () => {
    if (!toolPreview) return;
    try {
      await api.confirmImportTool({
        tool_name: toolPreview.tool_name,
        source_code: toolPreview.source_code,
        assign_bots: importAssignBots,
      });
      setToolPreview(null);
      setNotice('Custom Python tool imported locally!');
      await load();
    } catch (err) {
      setNotice(`Tool import failed: ${err}`);
    }
  };

  const handleDraftSkillAi = async () => {
    if (!skIdea.trim()) return;
    setDraftingAi(true);
    try {
      const d = await api.draftSkillAi(skIdea.trim());
      setSkName(d.name || '');
      setSkDesc(d.description || '');
      setSkTriggers(d.triggers || '');
      if (Array.isArray(d.recommended_tools)) setSkTools(d.recommended_tools);
      if (Array.isArray(d.steps) && d.steps.length) setSkSteps(d.steps);
      setSkExamples(d.examples || '');
    } catch (err) {
      setNotice(`AI draft failed: ${err}`);
    } finally {
      setDraftingAi(false);
    }
  };

  const handleSaveGuidedSkill = async () => {
    if (!skName.trim() || !skDesc.trim()) return;
    try {
      await api.createGuidedSkill({
        name: skName.trim(),
        description: skDesc.trim(),
        triggers: skTriggers,
        recommended_tools: skTools,
        steps: skSteps,
        examples: skExamples,
        assign_bots: skAssignBots,
      });
      setNotice(`Created custom skill "${skName}"!`);
      setTab('library');
      await load();
    } catch (err) {
      setNotice(`Failed to save skill: ${err}`);
    }
  };

  const handleGenerateToolPreview = async (): Promise<string> => {
    const res = await api.generateTool({
      name: tlName,
      description: tlDesc,
      template_kind: tlKind,
      risk_level: tlRisk,
      params: tlParams,
      cli_command: tlCliCmd,
      http_url: tlHttpUrl,
      http_method: tlHttpMethod,
      python_body: tlPyBody,
    });
    setTlGeneratedCode(res.source_code);
    setTlDryRunOut(null);
    return res.source_code;
  };

  const handleDryRun = async () => {
    try {
      const code = tlGeneratedCode || (await handleGenerateToolPreview());
      if (!code) return;
      const parsed = JSON.parse(tlTestArgsJson || '{}');
      const res = await api.dryRunTool(code, parsed);
      setTlDryRunOut(res.ok ? `PASS:\n${res.output}` : `FAIL:\n${res.error || res.output}`);
    } catch (err) {
      setTlDryRunOut(`Invalid test JSON or error: ${err}`);
    }
  };

  const handleSaveGuidedTool = async () => {
    if (!tlGeneratedCode) return;
    try {
      await api.confirmImportTool({
        tool_name: tlName,
        source_code: tlGeneratedCode,
        assign_bots: tlAssignBots,
      });
      setNotice(`Saved custom tool "${tlName}"!`);
      setTab('library');
      await load();
    } catch (err) {
      setNotice(`Failed to save tool: ${err}`);
    }
  };

  return (
    <div className="space-y-6 max-w-7xl">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Curated Tools &amp; Skills Studio</h1>
          <p className="text-sm text-slate-400 mt-1">
            100% local &amp; auditable (no remote OpenClaw/ClawHub downloads). Import your own files or build with guided wizards.
          </p>
        </div>
        <div className="flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-full bg-emerald-950/60 border border-emerald-500/30 text-emerald-300">
          <ShieldCheck className="w-4 h-4" /> Local-Only Library · Zero External Registry Fetches
        </div>
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-800 pb-3">
        {[
          { id: 'library', label: 'Curated & Custom Library', icon: BookOpen },
          { id: 'import', label: 'Manual Local Import', icon: Upload },
          { id: 'create-skill', label: 'Guided Skill Creator', icon: Sparkles },
          { id: 'create-tool', label: 'Guided Tool Creator + Sandbox', icon: Wrench },
        ].map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              onClick={() => setTab(t.id as StudioTab)}
              className={`px-3.5 py-2 rounded-lg text-xs font-semibold flex items-center gap-2 transition ${
                tab === t.id
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-900 text-slate-400 hover:text-white border border-slate-800'
              }`}
            >
              <Icon className="w-4 h-4" /> {t.label}
            </button>
          );
        })}
      </div>

      {notice && (
        <div className="rounded-lg bg-emerald-950/50 border border-emerald-500/30 px-4 py-2 text-xs text-emerald-200">
          {notice}
        </div>
      )}

      {/* TAB 1: CURATED & CUSTOM LIBRARY */}
      {tab === 'library' && (
        <div className="space-y-6">
          <div>
            <h2 className="text-base font-semibold text-white mb-3">
              Skills Library ({skills.length})
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {skills.map((s) => (
                <div key={s.slug} className="rounded-xl bg-slate-900/70 border border-slate-800 p-4 flex flex-col justify-between gap-3">
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-white">{s.name}</span>
                      <span
                        className={`text-[10px] px-2 py-0.5 rounded font-semibold uppercase ${
                          s.source === 'curated'
                            ? 'bg-indigo-500/20 text-indigo-300'
                            : 'bg-emerald-500/20 text-emerald-300'
                        }`}
                      >
                        {s.source}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-400 mt-0.5">
                      {s.category} · {s.origin_inspiration}
                    </div>
                    <p className="text-xs text-slate-300 mt-2">{s.description}</p>
                  </div>
                  <div className="flex items-center justify-between pt-2 border-t border-slate-800">
                    <button
                      onClick={() => setInspectSkill(s)}
                      className="text-xs text-indigo-300 hover:underline"
                    >
                      Inspect SKILL.md
                    </button>
                    {s.source === 'custom' && (
                      <button
                        onClick={() => api.deleteCustomSkill(s.slug).then(load)}
                        className="text-xs text-rose-400 hover:text-rose-300 flex items-center gap-1"
                      >
                        <Trash2 className="w-3.5 h-3.5" /> Delete
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div>
            <h2 className="text-base font-semibold text-white mb-3">
              Tools Library ({tools.length})
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {tools.map((t) => (
                <div key={t.name} className="rounded-xl bg-slate-900/70 border border-slate-800 p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-sm font-semibold text-white">{t.name}</span>
                    <span
                      className={`text-[10px] px-2 py-0.5 rounded font-semibold ${
                        t.risk_level === 'safe'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : 'bg-amber-500/20 text-amber-300'
                      }`}
                    >
                      {t.risk_level}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {t.category} · {t.source}
                  </div>
                  <p className="text-xs text-slate-300">{t.description}</p>
                  {t.source === 'custom' && (
                    <button
                      onClick={() => api.deleteCustomTool(t.name).then(load)}
                      className="text-xs text-rose-400 hover:text-rose-300 flex items-center gap-1 pt-1"
                    >
                      <Trash2 className="w-3.5 h-3.5" /> Delete Custom Tool
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: MANUAL LOCAL IMPORT */}
      {tab === 'import' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Import Skill */}
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
            <h3 className="text-base font-semibold text-white">Import Local Skill (.md or .zip)</h3>
            <p className="text-xs text-slate-400">
              Select a local <code className="text-slate-300">SKILL.md</code> or skill bundle <code className="text-slate-300">.zip</code> from your Mac. Autobots validates frontmatter and runs a security check before saving.
            </p>
            <input
              type="file"
              accept=".md,.zip"
              onChange={(e) => e.target.files?.[0] && handleSkillFile(e.target.files[0])}
              className="block w-full text-xs text-slate-300 file:mr-3 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-indigo-600 file:text-white file:font-semibold"
            />
            {skillPreview && (
              <div className="rounded-lg bg-slate-950 border border-slate-800 p-4 space-y-3">
                <div className="text-sm font-semibold text-white">
                  {skillPreview.name} <span className="text-xs font-mono text-slate-400">({skillPreview.slug})</span>
                </div>
                {skillPreview.warnings.length > 0 ? (
                  <div className="text-xs text-amber-300 bg-amber-950/50 border border-amber-500/30 p-2 rounded space-y-1">
                    {skillPreview.warnings.map((w, i) => (
                      <div key={i} className="flex items-center gap-1.5">
                        <AlertTriangle className="w-3.5 h-3.5 shrink-0" /> {w}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="text-xs text-emerald-300 flex items-center gap-1">
                    <CheckCircle2 className="w-3.5 h-3.5" /> No risky shell/credential patterns detected.
                  </div>
                )}
                <pre className="text-[11px] font-mono text-slate-300 max-h-40 overflow-auto whitespace-pre-wrap">
                  {skillPreview.body_preview}
                </pre>
                <div className="flex flex-wrap gap-1.5">
                  {bots.map((b) => (
                    <button
                      key={b.id}
                      onClick={() => setImportAssignBots((p) => toggleArr(p, b.id))}
                      className={`text-xs px-2 py-1 rounded border ${
                        importAssignBots.includes(b.id)
                          ? 'bg-indigo-600/30 border-indigo-400 text-indigo-200'
                          : 'bg-slate-900 border-slate-700 text-slate-400'
                      }`}
                    >
                      Assign @{b.id}
                    </button>
                  ))}
                </div>
                <button
                  onClick={handleConfirmSkillImport}
                  className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white"
                >
                  Confirm &amp; Import Skill
                </button>
              </div>
            )}
          </div>

          {/* Import Tool */}
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
            <h3 className="text-base font-semibold text-white">Import Local Python Tool (.py)</h3>
            <p className="text-xs text-slate-400">
              Select a <code className="text-slate-300">.py</code> module defining <code className="text-slate-300">TOOL_SPEC</code> and <code className="text-slate-300">run(args, ctx)</code>. Audited via Python AST before installation.
            </p>
            <input
              type="file"
              accept=".py"
              onChange={(e) => e.target.files?.[0] && handleToolFile(e.target.files[0])}
              className="block w-full text-xs text-slate-300 file:mr-3 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-indigo-600 file:text-white file:font-semibold"
            />
            {toolPreview && (
              <div className="rounded-lg bg-slate-950 border border-slate-800 p-4 space-y-3">
                <div className="text-sm font-semibold text-white font-mono">{toolPreview.tool_name}.py</div>
                <div className="text-xs">
                  {toolPreview.audit.valid ? (
                    <span className="text-emerald-300">AST Valid: TOOL_SPEC + run() found</span>
                  ) : (
                    <span className="text-rose-400">Invalid: Must define TOOL_SPEC and run(args, ctx)</span>
                  )}
                </div>
                {toolPreview.audit.warnings.length > 0 && (
                  <div className="text-xs text-amber-300 bg-amber-950/50 border border-amber-500/30 p-2 rounded">
                    {toolPreview.audit.warnings.join(' · ')}
                  </div>
                )}
                <pre className="text-[11px] font-mono text-slate-300 max-h-40 overflow-auto">
                  {toolPreview.source_code}
                </pre>
                {toolPreview.audit.valid && (
                  <button
                    onClick={handleConfirmToolImport}
                    className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white"
                  >
                    Confirm &amp; Import Tool
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: GUIDED SKILL CREATOR */}
      {tab === 'create-skill' && (
        <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-6 space-y-4 max-w-4xl">
          <div className="rounded-lg bg-indigo-950/40 border border-indigo-500/30 p-4 space-y-2">
            <div className="text-xs font-semibold text-indigo-200 flex items-center gap-1.5">
              <Sparkles className="w-4 h-4" /> Optional: Draft with AI (Gemini or local llama.cpp)
            </div>
            <div className="flex gap-2">
              <input
                value={skIdea}
                onChange={(e) => setSkIdea(e.target.value)}
                placeholder="Describe a workflow in plain English (e.g., Weekly ASEAN AI compliance digest)..."
                className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-white"
              />
              <button
                onClick={handleDraftSkillAi}
                disabled={draftingAi || !skIdea.trim()}
                className="px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-semibold text-white"
              >
                {draftingAi ? 'Drafting...' : 'Draft with AI'}
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="text-xs text-slate-400">Skill Name</label>
              <input
                value={skName}
                onChange={(e) => setSkName(e.target.value)}
                placeholder="e.g. Executive Briefing"
                className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <div>
              <label className="text-xs text-slate-400">Trigger Conditions</label>
              <input
                value={skTriggers}
                onChange={(e) => setSkTriggers(e.target.value)}
                placeholder="When user asks for a weekly briefing..."
                className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
          </div>

          <div>
            <label className="text-xs text-slate-400">Description</label>
            <input
              value={skDesc}
              onChange={(e) => setSkDesc(e.target.value)}
              placeholder="Concise description of what this skill teaches the bot"
              className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
            />
          </div>

          <div>
            <label className="text-xs text-slate-400">Recommended Tools</label>
            <div className="flex flex-wrap gap-1.5 mt-1">
              {tools.map((t) => (
                <button
                  key={t.name}
                  onClick={() => setSkTools((p) => toggleArr(p, t.name))}
                  className={`text-xs px-2.5 py-1 rounded border ${
                    skTools.includes(t.name)
                      ? 'bg-indigo-600/30 border-indigo-400 text-indigo-200'
                      : 'bg-slate-950 border-slate-800 text-slate-400'
                  }`}
                >
                  {t.name}
                </button>
              ))}
            </div>
          </div>

          <div>
            <div className="flex items-center justify-between">
              <label className="text-xs text-slate-400">Ordered Steps</label>
              <button
                onClick={() => setSkSteps((p) => [...p, ''])}
                className="text-xs text-indigo-300 flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" /> Add Step
              </button>
            </div>
            <div className="space-y-2 mt-1">
              {skSteps.map((st, idx) => (
                <input
                  key={idx}
                  value={st}
                  onChange={(e) =>
                    setSkSteps((p) => p.map((x, i) => (i === idx ? e.target.value : x)))
                  }
                  placeholder={`Step ${idx + 1}`}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
                />
              ))}
            </div>
          </div>

          <div>
            <label className="text-xs text-slate-400">Assign to Bots</label>
            <div className="flex flex-wrap gap-1.5 mt-1">
              {bots.map((b) => (
                <button
                  key={b.id}
                  onClick={() => setSkAssignBots((p) => toggleArr(p, b.id))}
                  className={`text-xs px-2.5 py-1 rounded border ${
                    skAssignBots.includes(b.id)
                      ? 'bg-emerald-600/30 border-emerald-400 text-emerald-200'
                      : 'bg-slate-950 border-slate-800 text-slate-400'
                  }`}
                >
                  {b.avatar} @{b.id}
                </button>
              ))}
            </div>
          </div>

          <button
            onClick={handleSaveGuidedSkill}
            className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-sm font-semibold text-white"
          >
            Save SKILL.md to Custom Library
          </button>
        </div>
      )}

      {/* TAB 4: GUIDED TOOL CREATOR + SANDBOX */}
      {tab === 'create-tool' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
            <h3 className="text-base font-semibold text-white">Guided Tool Builder</h3>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-xs text-slate-400">Tool Name (snake_case)</label>
                <input
                  value={tlName}
                  onChange={(e) => setTlName(e.target.value)}
                  className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs font-mono text-white"
                />
              </div>
              <div>
                <label className="text-xs text-slate-400">Risk Tier</label>
                <select
                  value={tlRisk}
                  onChange={(e) => setTlRisk(e.target.value as 'safe' | 'requires_approval')}
                  className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
                >
                  <option value="safe">Safe (auto-execute)</option>
                  <option value="requires_approval">Requires Telegram/UI Approval</option>
                </select>
              </div>
            </div>

            <div>
              <label className="text-xs text-slate-400">Description (shown to LLM)</label>
              <input
                value={tlDesc}
                onChange={(e) => setTlDesc(e.target.value)}
                className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
              />
            </div>

            <div>
              <label className="text-xs text-slate-400">Template Type</label>
              <div className="flex gap-2 mt-1">
                {(['python', 'cli', 'http'] as const).map((k) => (
                  <button
                    key={k}
                    onClick={() => setTlKind(k)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-semibold uppercase ${
                      tlKind === k ? 'bg-indigo-600 text-white' : 'bg-slate-950 text-slate-400'
                    }`}
                  >
                    {k}
                  </button>
                ))}
              </div>
            </div>

            {/* Parameter Builder */}
            <div className="space-y-2">
              <div className="flex justify-between items-center">
                <label className="text-xs text-slate-400">Parameters Schema</label>
                <button
                  onClick={() =>
                    setTlParams((p) => [
                      ...p,
                      { name: `arg_${p.length + 1}`, type: 'string', description: '', required: false },
                    ])
                  }
                  className="text-xs text-indigo-300 flex items-center gap-1"
                >
                  <Plus className="w-3 h-3" /> Add Param
                </button>
              </div>
              {tlParams.map((p, idx) => (
                <div key={idx} className="grid grid-cols-12 gap-1.5 items-center">
                  <input
                    value={p.name}
                    onChange={(e) =>
                      setTlParams((arr) =>
                        arr.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)),
                      )
                    }
                    placeholder="name"
                    className="col-span-3 rounded bg-slate-950 border border-slate-700 px-2 py-1 text-xs font-mono text-white"
                  />
                  <select
                    value={p.type}
                    onChange={(e) =>
                      setTlParams((arr) =>
                        arr.map((x, i) => (i === idx ? { ...x, type: e.target.value } : x)),
                      )
                    }
                    className="col-span-3 rounded bg-slate-950 border border-slate-700 px-2 py-1 text-xs text-white"
                  >
                    <option value="string">string</option>
                    <option value="integer">integer</option>
                    <option value="boolean">boolean</option>
                  </select>
                  <input
                    value={p.description}
                    onChange={(e) =>
                      setTlParams((arr) =>
                        arr.map((x, i) => (i === idx ? { ...x, description: e.target.value } : x)),
                      )
                    }
                    placeholder="description"
                    className="col-span-4 rounded bg-slate-950 border border-slate-700 px-2 py-1 text-xs text-white"
                  />
                  <label className="col-span-2 text-[10px] text-slate-300 flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={p.required}
                      onChange={(e) =>
                        setTlParams((arr) =>
                          arr.map((x, i) => (i === idx ? { ...x, required: e.target.checked } : x)),
                        )
                      }
                    />
                    Req
                  </label>
                </div>
              ))}
            </div>

            {tlKind === 'python' && (
              <div>
                <label className="text-xs text-slate-400">Python Function Body (args, ctx)</label>
                <textarea
                  rows={5}
                  value={tlPyBody}
                  onChange={(e) => setTlPyBody(e.target.value)}
                  className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 p-2.5 font-mono text-xs text-slate-200"
                />
              </div>
            )}

            {tlKind === 'cli' && (
              <div>
                <label className="text-xs text-slate-400">CLI Command Template</label>
                <input
                  value={tlCliCmd}
                  onChange={(e) => setTlCliCmd(e.target.value)}
                  className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 font-mono text-xs text-white"
                />
              </div>
            )}

            {tlKind === 'http' && (
              <div className="grid grid-cols-4 gap-2">
                <select
                  value={tlHttpMethod}
                  onChange={(e) => setTlHttpMethod(e.target.value)}
                  className="col-span-1 rounded-lg bg-slate-950 border border-slate-700 px-2 py-1.5 text-xs text-white"
                >
                  <option>GET</option>
                  <option>POST</option>
                </select>
                <input
                  value={tlHttpUrl}
                  onChange={(e) => setTlHttpUrl(e.target.value)}
                  className="col-span-3 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 font-mono text-xs text-white"
                />
              </div>
            )}

            <button
              onClick={handleGenerateToolPreview}
              className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white"
            >
              Generate Python Tool Code →
            </button>
          </div>

          {/* Code & Dry-Run Sandbox */}
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
            <h3 className="text-base font-semibold text-white">Generated Code &amp; Dry-Run Test Sandbox</h3>
            <textarea
              rows={12}
              value={tlGeneratedCode}
              onChange={(e) => setTlGeneratedCode(e.target.value)}
              placeholder="Click 'Generate Python Tool Code' on the left to inspect & edit..."
              className="w-full rounded-lg bg-slate-950 border border-slate-800 p-3 font-mono text-xs text-slate-200"
            />
            <div>
              <label className="text-xs text-slate-400">Test Arguments (JSON)</label>
              <div className="flex gap-2 mt-1">
                <input
                  value={tlTestArgsJson}
                  onChange={(e) => setTlTestArgsJson(e.target.value)}
                  className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 font-mono text-xs text-white"
                />
                <button
                  onClick={handleDryRun}
                  className="px-3.5 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-semibold text-white flex items-center gap-1"
                >
                  <Play className="w-3.5 h-3.5" /> Dry-Run Test
                </button>
              </div>
            </div>
            {tlDryRunOut && (
              <pre className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs font-mono text-slate-200 max-h-36 overflow-auto">
                {tlDryRunOut}
              </pre>
            )}

            <div className="flex flex-wrap gap-1.5">
              {bots.map((b) => (
                <button
                  key={b.id}
                  onClick={() => setTlAssignBots((p) => toggleArr(p, b.id))}
                  className={`text-xs px-2.5 py-1 rounded border ${
                    tlAssignBots.includes(b.id)
                      ? 'bg-emerald-600/30 border-emerald-400 text-emerald-200'
                      : 'bg-slate-950 border-slate-800 text-slate-400'
                  }`}
                >
                  Assign @{b.id}
                </button>
              ))}
            </div>

            <button
              onClick={handleSaveGuidedTool}
              disabled={!tlGeneratedCode}
              className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-xs font-semibold text-white"
            >
              Save Tool to Custom Library
            </button>
          </div>
        </div>
      )}

      {/* Inspect Skill Modal */}
      {inspectSkill && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-2xl w-full p-6 space-y-4">
            <div className="flex justify-between items-center">
              <h3 className="text-lg font-bold text-white">{inspectSkill.name}</h3>
              <button onClick={() => setInspectSkill(null)} className="text-xs text-slate-400 hover:text-white">
                Close
              </button>
            </div>
            <p className="text-xs font-mono text-slate-400">{inspectSkill.path}</p>
            <pre className="rounded-lg bg-slate-950 border border-slate-800 p-4 text-xs font-mono text-slate-200 max-h-[60vh] overflow-auto whitespace-pre-wrap">
              {inspectSkill.content}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
