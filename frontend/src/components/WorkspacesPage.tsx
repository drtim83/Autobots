import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRightLeft,
  AtSign,
  BookOpen,
  Check,
  Cpu,
  Edit3,
  FileText,
  Folder,
  FolderPlus,
  MessageSquarePlus,
  Mic,
  MicOff,
  Paperclip,
  Pin,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShieldAlert,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import { api } from '../api';
import { useVoiceInput } from '../hooks/useVoiceInput';
import type {
  ApprovalItem,
  Bot,
  KnowledgeDoc,
  KnowledgeHit,
  Workspace,
  WorkspaceMessage,
} from '../types';

interface Props {
  approvals: ApprovalItem[];
  wsTick: number;
  onRefreshApprovals: () => void;
}

export function WorkspacesPage({ approvals, wsTick, onRefreshApprovals }: Props) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [selectedWsId, setSelectedWsId] = useState<string>('');
  const [selectedThreadId, setSelectedThreadId] = useState<string>('');
  const [messages, setMessages] = useState<WorkspaceMessage[]>([]);
  const [sending, setSending] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  // Composer + @mention autocomplete + model override + voice
  const [input, setInput] = useState('');
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [policyOverride, setPolicyOverride] = useState<'' | 'local' | 'flash' | 'pro'>(() => {
    try {
      const saved = window.localStorage.getItem('autobots_ws_policy_override');
      return saved === 'local' || saved === 'flash' || saved === 'pro' ? saved : '';
    } catch {
      return '';
    }
  });
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const handlePolicyChange = (val: '' | 'local' | 'flash' | 'pro') => {
    setPolicyOverride(val);
    try {
      window.localStorage.setItem('autobots_ws_policy_override', val);
    } catch {
      /* ignore */
    }
  };

  const appendVoice = useCallback((text: string) => {
    setInput((prev) => {
      if (!prev) return text;
      return /\s$/.test(prev) ? `${prev}${text}` : `${prev} ${text}`;
    });
  }, []);
  const voice = useVoiceInput({ onFinalTranscript: appendVoice });

  // Create Workspace / Folder / Edit Brief drawers
  const [showNewWs, setShowNewWs] = useState(false);
  const [newWsName, setNewWsName] = useState('');
  const [newWsIcon, setNewWsIcon] = useState('🚀');
  const [newWsDesc, setNewWsDesc] = useState('');
  const [newWsBrief, setNewWsBrief] = useState('');
  const [newFolderName, setNewFolderName] = useState('');
  const [showFolderInput, setShowFolderInput] = useState(false);

  const [editingWs, setEditingWs] = useState(false);
  const [editBrief, setEditBrief] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editDefaultBot, setEditDefaultBot] = useState('optimus');
  const [editBotIds, setEditBotIds] = useState<string[]>([]);

  // Knowledge panel
  const [showKb, setShowKb] = useState(true);
  const [kbScopeType, setKbScopeType] = useState<'all' | 'workspace' | 'global' | 'bot'>('all');
  const [kbBotId, setKbBotId] = useState('optimus');
  const [kbDocs, setKbDocs] = useState<KnowledgeDoc[]>([]);
  const [kbFilter, setKbFilter] = useState('');
  const [kbSyncing, setKbSyncing] = useState(false);
  const [kbNotice, setKbNotice] = useState('');
  const [kbUploading, setKbUploading] = useState(false);
  const [showNoteForm, setShowNoteForm] = useState(false);
  const [noteTitle, setNoteTitle] = useState('');
  const [noteBody, setNoteBody] = useState('');
  const [showDriveForm, setShowDriveForm] = useState(false);
  const [driveFileId, setDriveFileId] = useState('');
  const [kbSearchQ, setKbSearchQ] = useState('');
  const [kbHits, setKbHits] = useState<KnowledgeHit[]>([]);
  const [activeCit, setActiveCit] = useState<string | null>(null);

  const currentWs = useMemo(
    () => workspaces.find((w) => w.id === selectedWsId) || workspaces[0] || null,
    [workspaces, selectedWsId],
  );

  const botsById = useMemo(() => {
    const map: Record<string, Bot> = {};
    for (const b of bots) map[b.id] = b;
    return map;
  }, [bots]);

  const loadAll = async (keepWs = true, keepThread = true) => {
    try {
      const [wsRes, botsRes] = await Promise.all([api.listWorkspaces(), api.listBots()]);
      setWorkspaces(wsRes.workspaces);
      setBots(botsRes.bots);
      const targetWs =
        (keepWs && wsRes.workspaces.find((w) => w.id === selectedWsId)) ||
        wsRes.workspaces[0];
      if (targetWs) {
        setSelectedWsId(targetWs.id);
        const targetThr =
          (keepThread && targetWs.threads.find((t) => t.id === selectedThreadId)) ||
          targetWs.threads[0];
        setSelectedThreadId(targetThr ? targetThr.id : '');
      } else {
        setSelectedWsId('');
        setSelectedThreadId('');
      }
      if (botsRes.bots.length && !botsRes.bots.some((b) => b.id === kbBotId)) {
        setKbBotId(botsRes.bots[0].id);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  useEffect(() => {
    loadAll(false, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!selectedThreadId) {
      setMessages([]);
      return;
    }
    let cancelled = false;
    api
      .listThreadMessages(selectedThreadId)
      .then((res) => {
        if (!cancelled) setMessages(res.messages);
      })
      .catch((err) => {
        if (!cancelled) setErrorMsg(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [selectedThreadId, wsTick]);

  const refreshKb = async () => {
    try {
      if (kbScopeType === 'global') {
        const res = await api.listKnowledge('global');
        setKbDocs(res.docs);
        return;
      }
      if (kbScopeType === 'all') {
        const res = currentWs?.id
          ? await api.listKnowledge('workspace', currentWs.id, true)
          : await api.listKnowledge('global');
        setKbDocs(res.docs);
        return;
      }
      const targetId = kbScopeType === 'workspace' ? currentWs?.id || '' : kbBotId;
      if (!targetId) {
        setKbDocs([]);
        return;
      }
      const res = await api.listKnowledge(kbScopeType, targetId, false);
      setKbDocs(res.docs);
    } catch {
      /* ignore */
    }
  };

  useEffect(() => {
    setKbHits([]);
    refreshKb();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kbScopeType, kbBotId, currentWs?.id]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, sending]);

  const handleSelectWs = (ws: Workspace) => {
    setSelectedWsId(ws.id);
    setSelectedThreadId(ws.threads[0]?.id || '');
    setEditingWs(false);
  };

  const openEditWs = () => {
    if (!currentWs) return;
    setEditDesc(currentWs.description || '');
    setEditBrief(currentWs.brief || '');
    setEditDefaultBot(currentWs.default_bot_id || 'optimus');
    setEditBotIds(currentWs.bot_ids || []);
    setEditingWs(true);
  };

  const handleSaveWs = async () => {
    if (!currentWs) return;
    setErrorMsg('');
    try {
      await api.updateWorkspace(currentWs.id, {
        description: editDesc,
        brief: editBrief,
        default_bot_id: editDefaultBot,
        bot_ids: editBotIds,
      });
      setEditingWs(false);
      await loadAll(true, true);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDeleteWs = async () => {
    if (!currentWs || workspaces.length <= 1) return;
    if (!window.confirm(`Delete workspace "${currentWs.name}" and all its threads & workspace knowledge docs?`)) {
      return;
    }
    setErrorMsg('');
    try {
      await api.deleteWorkspace(currentWs.id);
      setEditingWs(false);
      await loadAll(false, false);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCreateWs = async () => {
    if (!newWsName.trim()) return;
    setErrorMsg('');
    try {
      const created = await api.createWorkspace({
        name: newWsName.trim(),
        icon: newWsIcon.trim() || '🚀',
        description: newWsDesc.trim(),
        brief: newWsBrief.trim(),
        bot_ids: bots.slice(0, 5).map((b) => b.id),
      });
      setShowNewWs(false);
      setNewWsName('');
      setNewWsDesc('');
      setNewWsBrief('');
      await loadAll(false, false);
      setSelectedWsId(created.id);
      setSelectedThreadId(created.threads[0]?.id || '');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCreateFolder = async () => {
    if (!currentWs || !newFolderName.trim()) return;
    setErrorMsg('');
    try {
      await api.createFolder(currentWs.id, newFolderName.trim());
      setNewFolderName('');
      setShowFolderInput(false);
      await loadAll(true, true);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDeleteFolder = async (folderId: string) => {
    setErrorMsg('');
    try {
      await api.deleteFolder(folderId);
      await loadAll(true, true);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleNewThread = async (folderId = '') => {
    if (!currentWs) return;
    setErrorMsg('');
    try {
      const thr = await api.createThread(currentWs.id, { title: 'New Thread', folder_id: folderId });
      await loadAll(true, true);
      setSelectedThreadId(thr.id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleComposerChange = (val: string) => {
    setInput(val);
    const el = inputRef.current;
    const cursor = el?.selectionStart ?? val.length;
    const upto = val.slice(0, cursor);
    const match = upto.match(/(?:^|\s)@([a-zA-Z0-9_-]*)$/);
    setMentionQuery(match ? match[1].toLowerCase() : null);
  };

  const insertMention = (botId: string) => {
    const el = inputRef.current;
    const cursor = el?.selectionStart ?? input.length;
    const upto = input.slice(0, cursor);
    const after = input.slice(cursor);
    let replaced: string;
    if (/(?:^|\s)@([a-zA-Z0-9_-]*)$/.test(upto)) {
      replaced = upto.replace(/@([a-zA-Z0-9_-]*)$/, `@${botId} `);
    } else {
      const pad = upto && !/\s$/.test(upto) ? ' ' : '';
      replaced = `${upto}${pad}@${botId} `;
    }
    const nextPos = replaced.length;
    setInput(replaced + after);
    setMentionQuery(null);
    setTimeout(() => {
      if (inputRef.current) {
        inputRef.current.focus();
        inputRef.current.setSelectionRange(nextPos, nextPos);
      }
    }, 0);
  };

  const mentionCandidates = useMemo(() => {
    if (mentionQuery === null) return [];
    const pool = currentWs?.bot_ids?.length
      ? bots.filter((b) => currentWs.bot_ids.includes(b.id) || mentionQuery.length > 0)
      : bots;
    return pool.filter(
      (b) =>
        b.id.toLowerCase().includes(mentionQuery) ||
        b.name.toLowerCase().includes(mentionQuery),
    );
  }, [mentionQuery, bots, currentWs]);

  const handleSend = async () => {
    if (voice.listening) voice.stop();
    const text = input.trim();
    if (!text || !selectedThreadId || sending) return;
    setErrorMsg('');
    setInput('');
    setMentionQuery(null);
    setSending(true);
    try {
      await api.sendThreadMessage(selectedThreadId, text, policyOverride || undefined);
      const [msgRes] = await Promise.all([
        api.listThreadMessages(selectedThreadId),
        loadAll(true, true),
      ]);
      setMessages(msgRes.messages);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };

  const kbUploadScope: 'workspace' | 'bot' = kbScopeType === 'bot' ? 'bot' : 'workspace';
  const kbUploadTargetId = kbUploadScope === 'bot' ? kbBotId : currentWs?.id || '';

  const handleFileUpload = async (files: FileList | null) => {
    if (!files || !files.length) return;
    if (!kbUploadTargetId) return;
    setKbUploading(true);
    setErrorMsg('');
    try {
      for (const f of Array.from(files)) {
        await api.uploadKnowledge(kbUploadScope, kbUploadTargetId, f);
      }
      await refreshKb();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setKbUploading(false);
    }
  };

  const handleAddNote = async () => {
    if (!kbUploadTargetId || !noteTitle.trim() || !noteBody.trim()) return;
    setErrorMsg('');
    try {
      await api.addKnowledgeNote({
        scope_type: kbUploadScope,
        scope_id: kbUploadTargetId,
        title: noteTitle.trim(),
        content: noteBody.trim(),
      });
      setNoteTitle('');
      setNoteBody('');
      setShowNoteForm(false);
      await refreshKb();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleImportDrive = async () => {
    if (!kbUploadTargetId || !driveFileId.trim()) return;
    setKbUploading(true);
    setErrorMsg('');
    try {
      await api.importKnowledgeDrive({
        scope_type: kbUploadScope,
        scope_id: kbUploadTargetId,
        file_id: driveFileId.trim(),
      });
      setDriveFileId('');
      setShowDriveForm(false);
      await refreshKb();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setKbUploading(false);
    }
  };

  const handleSyncDownloads = async () => {
    if (kbSyncing) return;
    setKbSyncing(true);
    setKbNotice('');
    setErrorMsg('');
    try {
      const res = await api.startLocalSwarm('kb', 'index downloads');
      const runId = res.run?.id || '';
      setKbNotice(
        runId
          ? `Syncing Mac Downloads (OCR + Nomic v1.5) via ${runId}. Check Swarm tab or refresh shortly.`
          : 'Downloads sync started.',
      );
      setTimeout(() => {
        refreshKb();
      }, 6000);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setKbSyncing(false);
    }
  };

  const filteredKbDocs = useMemo(() => {
    const q = kbFilter.trim().toLowerCase();
    if (!q) return kbDocs;
    return kbDocs.filter(
      (d) =>
        (d.title || '').toLowerCase().includes(q) ||
        (d.filename || '').toLowerCase().includes(q) ||
        (d.source_type || '').toLowerCase().includes(q),
    );
  }, [kbDocs, kbFilter]);

  const handleKbSearch = async () => {
    if (!kbSearchQ.trim()) {
      setKbHits([]);
      return;
    }
    setErrorMsg('');
    try {
      const res = await api.searchKnowledge(kbSearchQ.trim(), currentWs?.id || '', kbBotId, 5);
      setKbHits(res.hits);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const currentThread = currentWs?.threads.find((t) => t.id === selectedThreadId) || null;
  const workspaceMates = (currentWs?.bot_ids || []).map((id) => botsById[id]).filter(Boolean);

  return (
    <div className="flex h-[calc(100vh-4rem)] gap-4">
      {/* Left Pane: Workspaces, Folders & Threads */}
      <aside className="w-64 shrink-0 rounded-xl border border-slate-800 bg-slate-900/60 flex flex-col overflow-hidden">
        <div className="p-3 border-b border-slate-800 flex items-center justify-between">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Workspaces</span>
          <button
            onClick={() => setShowNewWs((s) => !s)}
            className="text-xs px-2 py-1 rounded bg-indigo-600/80 hover:bg-indigo-500 text-white flex items-center gap-1"
          >
            <Plus className="w-3 h-3" /> New
          </button>
        </div>

        {showNewWs && (
          <div className="p-3 border-b border-slate-800 bg-slate-950/80 space-y-2">
            <div className="flex gap-1.5">
              <input
                value={newWsIcon}
                onChange={(e) => setNewWsIcon(e.target.value)}
                className="w-10 px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs text-center"
              />
              <input
                value={newWsName}
                onChange={(e) => setNewWsName(e.target.value)}
                placeholder="Workspace name"
                className="flex-1 px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
              />
            </div>
            <input
              value={newWsDesc}
              onChange={(e) => setNewWsDesc(e.target.value)}
              placeholder="Short description"
              className="w-full px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
            />
            <textarea
              value={newWsBrief}
              onChange={(e) => setNewWsBrief(e.target.value)}
              placeholder="Shared Workspace Brief / instructions..."
              rows={2}
              className="w-full px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
            />
            <div className="flex justify-end gap-1.5">
              <button onClick={() => setShowNewWs(false)} className="text-xs px-2 py-1 text-slate-400">
                Cancel
              </button>
              <button onClick={handleCreateWs} className="text-xs px-2.5 py-1 rounded bg-emerald-600 text-white">
                Create
              </button>
            </div>
          </div>
        )}

        <div className="p-2 space-y-1 border-b border-slate-800 max-h-40 overflow-y-auto">
          {workspaces.map((ws) => (
            <button
              key={ws.id}
              onClick={() => handleSelectWs(ws)}
              className={`w-full text-left px-2.5 py-1.5 rounded-lg text-xs flex items-center justify-between transition ${
                currentWs?.id === ws.id
                  ? 'bg-indigo-600/25 border border-indigo-500/50 text-white font-semibold'
                  : 'text-slate-300 hover:bg-slate-800/60'
              }`}
            >
              <span className="truncate">
                {ws.icon} {ws.name}
              </span>
              <span className="text-[10px] text-slate-400">{ws.bot_ids?.length || 0}m</span>
            </button>
          ))}
        </div>

        {/* Folders + Threads inside selected workspace */}
        <div className="px-3 py-2 border-b border-slate-800 flex items-center justify-between">
          <span className="text-[11px] font-semibold text-slate-400">Threads</span>
          <div className="flex gap-1">
            <button
              onClick={() => setShowFolderInput((s) => !s)}
              title="New Folder"
              className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white"
            >
              <FolderPlus className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => handleNewThread(currentWs?.folders[0]?.id || '')}
              title="New Thread"
              className="p-1 rounded hover:bg-slate-800 text-indigo-400 hover:text-indigo-300"
            >
              <MessageSquarePlus className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {showFolderInput && (
          <div className="p-2 border-b border-slate-800 flex gap-1">
            <input
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="Folder name..."
              className="flex-1 px-2 py-1 rounded bg-slate-950 border border-slate-700 text-xs"
            />
            <button onClick={handleCreateFolder} className="px-2 py-1 rounded bg-indigo-600 text-xs text-white">
              Add
            </button>
          </div>
        )}

        <div className="flex-1 overflow-y-auto p-2 space-y-3">
          {(currentWs?.folders || []).map((fld) => {
            const fldThreads = (currentWs?.threads || []).filter((t) => t.folder_id === fld.id);
            return (
              <div key={fld.id} className="space-y-1">
                <div className="group flex items-center justify-between px-1.5 text-[11px] text-slate-400">
                  <span className="flex items-center gap-1 font-medium truncate">
                    <Folder className="w-3 h-3 shrink-0" /> <span className="truncate">{fld.name}</span>
                  </span>
                  <span className="flex items-center gap-1 shrink-0">
                    <button
                      onClick={() => handleNewThread(fld.id)}
                      className="hover:text-white text-[11px]"
                      title="New thread in folder"
                    >
                      +
                    </button>
                    <button
                      onClick={() => handleDeleteFolder(fld.id)}
                      className="hidden group-hover:inline text-slate-500 hover:text-rose-400"
                      title="Delete folder (moves threads to Other Threads)"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </span>
                </div>
                {fldThreads.map((thr) => (
                  <div
                    key={thr.id}
                    onClick={() => setSelectedThreadId(thr.id)}
                    className={`group flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs cursor-pointer ${
                      selectedThreadId === thr.id
                        ? 'bg-slate-800 text-white font-medium'
                        : 'text-slate-400 hover:bg-slate-800/40 hover:text-slate-200'
                    }`}
                  >
                    <span className="truncate flex items-center gap-1">
                      {thr.pinned ? <Pin className="w-2.5 h-2.5 text-amber-400 shrink-0" /> : null}
                      <span className="truncate">{thr.title}</span>
                    </span>
                    <span className="hidden group-hover:flex items-center gap-1 shrink-0">
                      <button
                        onClick={async (e) => {
                          e.stopPropagation();
                          try {
                            await api.updateThread(thr.id, { pinned: !thr.pinned });
                            await loadAll(true, true);
                          } catch (err) {
                            setErrorMsg(err instanceof Error ? err.message : String(err));
                          }
                        }}
                        className="text-slate-500 hover:text-amber-400"
                      >
                        <Pin className="w-3 h-3" />
                      </button>
                      <button
                        onClick={async (e) => {
                          e.stopPropagation();
                          try {
                            await api.deleteThread(thr.id);
                            await loadAll(true, false);
                          } catch (err) {
                            setErrorMsg(err instanceof Error ? err.message : String(err));
                          }
                        }}
                        className="text-slate-500 hover:text-rose-400"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            );
          })}

          {(() => {
            const folderIds = new Set((currentWs?.folders || []).map((f) => f.id));
            const unfiled = (currentWs?.threads || []).filter((t) => !folderIds.has(t.folder_id));
            if (!unfiled.length) return null;
            return (
              <div className="space-y-1">
                <div className="px-1.5 text-[11px] text-slate-500">Other Threads</div>
                {unfiled.map((thr) => (
                  <div
                    key={thr.id}
                    onClick={() => setSelectedThreadId(thr.id)}
                    className={`group flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs cursor-pointer ${
                      selectedThreadId === thr.id
                        ? 'bg-slate-800 text-white font-medium'
                        : 'text-slate-400 hover:bg-slate-800/40 hover:text-slate-200'
                    }`}
                  >
                    <span className="truncate flex items-center gap-1">
                      {thr.pinned ? <Pin className="w-2.5 h-2.5 text-amber-400 shrink-0" /> : null}
                      <span className="truncate">{thr.title}</span>
                    </span>
                    <span className="hidden group-hover:flex items-center gap-1 shrink-0">
                      <button
                        onClick={async (e) => {
                          e.stopPropagation();
                          try {
                            await api.updateThread(thr.id, { pinned: !thr.pinned });
                            await loadAll(true, true);
                          } catch (err) {
                            setErrorMsg(err instanceof Error ? err.message : String(err));
                          }
                        }}
                        className="text-slate-500 hover:text-amber-400"
                      >
                        <Pin className="w-3 h-3" />
                      </button>
                      <button
                        onClick={async (e) => {
                          e.stopPropagation();
                          try {
                            await api.deleteThread(thr.id);
                            await loadAll(true, false);
                          } catch (err) {
                            setErrorMsg(err instanceof Error ? err.message : String(err));
                          }
                        }}
                        className="text-slate-500 hover:text-rose-400"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            );
          })()}
        </div>
      </aside>

      {/* Center Pane: Multi-Mate Thread */}
      <section className="flex-1 rounded-xl border border-slate-800 bg-slate-900/40 flex flex-col overflow-hidden min-w-0">
        {/* Header */}
        <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between gap-3 bg-slate-900/70">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-white truncate">
                {currentWs ? `${currentWs.icon} ${currentWs.name}` : 'Workspaces'}
              </h2>
              {currentThread && (
                <span className="text-xs text-slate-400 truncate">/ {currentThread.title}</span>
              )}
            </div>
            <div className="flex items-center gap-1.5 mt-1 flex-wrap">
              {workspaceMates.map((m) => (
                <button
                  key={m.id}
                  onClick={() => insertMention(m.id)}
                  title={`Click to @mention ${m.name} (${m.model_policy})`}
                  className="px-2 py-0.5 rounded-full bg-slate-800 hover:bg-indigo-600/40 border border-slate-700 text-[11px] text-slate-200 flex items-center gap-1 transition"
                >
                  <span>{m.avatar}</span>
                  <span>@{m.id}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {currentWs && (
              <button
                onClick={openEditWs}
                className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1"
              >
                <Edit3 className="w-3.5 h-3.5" /> Brief & Mates
              </button>
            )}
            <button
              onClick={() => setShowKb((s) => !s)}
              className={`px-2.5 py-1.5 rounded-lg text-xs flex items-center gap-1 border ${
                showKb
                  ? 'bg-indigo-600/20 border-indigo-500/40 text-indigo-300'
                  : 'bg-slate-800 border-slate-700 text-slate-300'
              }`}
            >
              <BookOpen className="w-3.5 h-3.5" /> Knowledge
            </button>
          </div>
        </div>

        {/* Edit Brief & Mates Drawer */}
        {editingWs && currentWs && (
          <div className="p-4 border-b border-slate-800 bg-slate-950/90 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-indigo-300">Workspace Brief & Assigned Mates</span>
              <button onClick={() => setEditingWs(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>
            <input
              value={editDesc}
              onChange={(e) => setEditDesc(e.target.value)}
              placeholder="Workspace description..."
              className="w-full px-3 py-1.5 rounded bg-slate-900 border border-slate-700 text-xs"
            />
            <textarea
              value={editBrief}
              onChange={(e) => setEditBrief(e.target.value)}
              rows={2}
              placeholder="Shared Workspace Brief injected into all Mates in this workspace..."
              className="w-full px-3 py-1.5 rounded bg-slate-900 border border-slate-700 text-xs"
            />
            <div className="flex flex-wrap gap-1.5">
              {bots.map((b) => {
                const selected = editBotIds.includes(b.id);
                return (
                  <button
                    key={b.id}
                    onClick={() =>
                      setEditBotIds((prev) =>
                        prev.includes(b.id) ? prev.filter((x) => x !== b.id) : [...prev, b.id],
                      )
                    }
                    className={`px-2 py-1 rounded text-xs border flex items-center gap-1 ${
                      selected
                        ? 'bg-indigo-600/30 border-indigo-500 text-white'
                        : 'bg-slate-900 border-slate-800 text-slate-400'
                    }`}
                  >
                    {selected ? <Check className="w-3 h-3 text-emerald-400" /> : null}
                    {b.avatar} @{b.id}
                  </button>
                );
              })}
            </div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs">
                <span className="text-slate-400">Default Mate (when no @mention):</span>
                <select
                  value={editDefaultBot}
                  onChange={(e) => setEditDefaultBot(e.target.value)}
                  className="px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
                >
                  {bots.map((b) => (
                    <option key={b.id} value={b.id}>
                      @{b.id} ({b.name})
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex items-center gap-2">
                {workspaces.length > 1 && (
                  <button
                    onClick={handleDeleteWs}
                    className="px-2.5 py-1.5 rounded bg-rose-600/20 hover:bg-rose-600/40 border border-rose-500/40 text-xs text-rose-300 flex items-center gap-1"
                  >
                    <Trash2 className="w-3 h-3" /> Delete Workspace
                  </button>
                )}
                <button onClick={handleSaveWs} className="px-3 py-1.5 rounded bg-emerald-600 text-xs font-semibold text-white">
                  Save Workspace
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Inline Approval Banner */}
        {approvals.length > 0 && (
          <div className="px-4 py-2 bg-amber-500/10 border-b border-amber-500/30 space-y-1.5">
            {approvals.map((a) => (
              <div key={a.id} className="flex items-center justify-between gap-2 text-xs">
                <span className="text-amber-200 flex items-center gap-1.5 truncate">
                  <ShieldAlert className="w-3.5 h-3.5 text-amber-400 shrink-0" />
                  <strong>@{a.bot_id}</strong> asks: {a.reason}
                </span>
                <div className="flex gap-1.5 shrink-0">
                  <button
                    onClick={async () => {
                      try {
                        await api.approve(a.id);
                        onRefreshApprovals();
                      } catch (err) {
                        setErrorMsg(err instanceof Error ? err.message : String(err));
                      }
                    }}
                    className="px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold"
                  >
                    Approve
                  </button>
                  <button
                    onClick={async () => {
                      try {
                        await api.deny(a.id);
                        onRefreshApprovals();
                      } catch (err) {
                        setErrorMsg(err instanceof Error ? err.message : String(err));
                      }
                    }}
                    className="px-2.5 py-1 rounded bg-rose-600/80 text-white"
                  >
                    Deny
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Messages Feed */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {messages.map((m) => {
            if (m.sender_type === 'user') {
              return (
                <div key={m.id} className="flex justify-end">
                  <div className="max-w-2xl rounded-2xl rounded-tr-sm bg-indigo-600/90 text-white px-4 py-2.5 text-xs whitespace-pre-wrap shadow">
                    {m.content}
                  </div>
                </div>
              );
            }
            const mate = botsById[m.sender_bot_id];
            return (
              <div key={m.id} className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-2 max-w-3xl">
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <div className="flex items-center gap-2">
                    <span className="text-base">{mate?.avatar || '🤖'}</span>
                    <span className="font-bold text-white">{mate?.name || m.sender_bot_id}</span>
                    <span className="text-indigo-300 font-mono">@{m.sender_bot_id}</span>
                    {m.handoff_from && (
                      <span className="px-1.5 py-0.5 rounded bg-cyan-500/15 border border-cyan-500/30 text-cyan-300 flex items-center gap-1">
                        <ArrowRightLeft className="w-2.5 h-2.5" /> from @{m.handoff_from}
                      </span>
                    )}
                  </div>
                  {m.model_used && <span className="text-slate-500 font-mono">{m.model_used}</span>}
                </div>

                <div className="text-xs text-slate-200 whitespace-pre-wrap leading-relaxed">{m.content}</div>

                {m.citations?.length > 0 && (
                  <div className="pt-1 space-y-1">
                    <div className="flex flex-wrap gap-1.5">
                      {m.citations.map((c, idx) => {
                        const key = `${m.id}_${idx}`;
                        return (
                          <button
                            key={key}
                            onClick={() => setActiveCit(activeCit === key ? null : key)}
                            className="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-[11px] flex items-center gap-1 hover:bg-emerald-500/20"
                          >
                            <FileText className="w-2.5 h-2.5" /> {c.citation}
                          </button>
                        );
                      })}
                    </div>
                    {m.citations.map((c, idx) => {
                      const key = `${m.id}_${idx}`;
                      if (activeCit !== key) return null;
                      return (
                        <div key={`${key}_preview`} className="p-2 rounded bg-slate-950 border border-slate-800 text-[11px] text-slate-300">
                          <span className="font-semibold text-emerald-300">{c.citation}:</span> {c.snippet}
                        </div>
                      );
                    })}
                  </div>
                )}

                {m.tool_calls?.length > 0 && (
                  <details className="text-[11px] text-slate-400 pt-1">
                    <summary className="cursor-pointer flex items-center gap-1 hover:text-slate-200">
                      <Wrench className="w-3 h-3" /> {m.tool_calls.length} tool step(s)
                    </summary>
                    <div className="mt-1.5 space-y-1">
                      {m.tool_calls.map((tc, i) => (
                        <div key={i} className="p-2 rounded bg-slate-950 border border-slate-800 font-mono text-[10px]">
                          <div>
                            <strong>{String(tc.tool)}</strong> [{String(tc.status)}]
                          </div>
                          <div className="text-slate-400 truncate">{String(tc.output || '')}</div>
                        </div>
                      ))}
                    </div>
                  </details>
                )}
              </div>
            );
          })}

          {sending && (
            <div className="text-xs text-indigo-300 animate-pulse flex items-center gap-2">
              <AtSign className="w-3.5 h-3.5" /> Collaborating across mentioned Mates...
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        {errorMsg && (
          <div className="mx-4 mb-2 px-3 py-1.5 rounded bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300 flex justify-between">
            <span>{errorMsg}</span>
            <button onClick={() => setErrorMsg('')}>
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Composer + @mention Popover */}
        <div className="p-3 border-t border-slate-800 bg-slate-900/70 relative">
          {mentionQuery !== null && mentionCandidates.length > 0 && (
            <div className="absolute bottom-20 left-4 w-72 rounded-xl border border-slate-700 bg-slate-950 shadow-xl p-1.5 space-y-0.5 z-20">
              <div className="px-2 py-1 text-[10px] uppercase tracking-wider text-slate-400">
                Mention Mate
              </div>
              {mentionCandidates.slice(0, 6).map((b) => (
                <button
                  key={b.id}
                  onClick={() => insertMention(b.id)}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-indigo-600/30 text-xs flex items-center justify-between"
                >
                  <span>
                    {b.avatar} <strong>@{b.id}</strong>{' '}
                    <span className="text-slate-400">{b.name}</span>
                  </span>
                  <span className="text-[10px] text-slate-500">{b.model_policy}</span>
                </button>
              ))}
            </div>
          )}

          {/* Model Switcher + @wheeljack Shortcut Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <div className="flex items-center gap-1 flex-wrap">
              <span className="text-[10px] uppercase tracking-wider text-slate-500 flex items-center gap-1 mr-1">
                <Cpu className="w-3 h-3" /> Model
              </span>
              {(
                [
                  ['', 'Auto'],
                  ['local', 'Local'],
                  ['flash', 'Gemini Flash'],
                  ['pro', 'Gemini Pro'],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key || 'auto'}
                  type="button"
                  onClick={() => handlePolicyChange(key)}
                  className={`px-2 py-0.5 rounded-md text-[10px] font-medium border transition ${
                    policyOverride === key
                      ? key === 'local'
                        ? 'bg-emerald-600/30 border-emerald-500/60 text-emerald-200'
                        : key === 'pro'
                          ? 'bg-amber-600/30 border-amber-500/60 text-amber-200'
                          : key === 'flash'
                            ? 'bg-cyan-600/30 border-cyan-500/60 text-cyan-200'
                            : 'bg-indigo-600/30 border-indigo-500/60 text-indigo-200'
                      : 'bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => {
                if (!policyOverride) handlePolicyChange('pro');
                setInput((prev) =>
                  prev.includes('@wheeljack') ? prev : `@wheeljack ${prev.trimStart()}`,
                );
                inputRef.current?.focus();
              }}
              title="Route a safe fix or upgrade to @wheeljack (auto-backup, verify, approval-gated restart with rollback)"
              className="px-2 py-0.5 rounded-md bg-slate-800 hover:bg-amber-600/25 border border-slate-700 hover:border-amber-500/40 text-[10px] text-amber-200 flex items-center gap-1 transition"
            >
              <Wrench className="w-2.5 h-2.5" /> @wheeljack Fix/Upgrade
            </button>
          </div>

          {(voice.listening || voice.error) && (
            <div
              className={`mb-2 px-2.5 py-1 rounded-lg text-[11px] flex items-center justify-between gap-2 border ${
                voice.error
                  ? 'bg-rose-500/10 border-rose-500/30 text-rose-300'
                  : 'bg-red-500/10 border-red-500/30 text-red-200'
              }`}
            >
              <span className="truncate">
                {voice.error ? voice.error : `Listening… ${voice.interim || '(speak your command)'}`}
              </span>
              {voice.error && (
                <button onClick={voice.clearError} className="shrink-0">
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          )}

          <div className="flex gap-2 items-end">
            <textarea
              ref={inputRef}
              value={input}
              onChange={(e) => handleComposerChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  if (mentionQuery !== null && mentionCandidates.length > 0) {
                    insertMention(mentionCandidates[0].id);
                  } else {
                    handleSend();
                  }
                }
              }}
              placeholder="Message or @mention multiple Mates (e.g. @perceptor @wheeljack)..."
              rows={2}
              className="flex-1 px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-slate-100 focus:outline-none focus:border-indigo-500 resize-none"
            />
            <button
              type="button"
              onClick={voice.toggle}
              disabled={!voice.supported}
              title={
                !voice.supported
                  ? 'Voice-to-text is not supported in this browser (try Chrome, Edge, or Safari)'
                  : voice.listening
                    ? 'Stop listening'
                    : 'Speak command (voice-to-text)'
              }
              className={`px-3 py-2.5 rounded-xl border text-xs flex items-center justify-center transition disabled:opacity-40 ${
                voice.listening
                  ? 'bg-red-600 hover:bg-red-500 border-red-400 text-white animate-pulse'
                  : 'bg-slate-800 hover:bg-slate-700 border-slate-700 text-slate-200'
              }`}
            >
              {voice.listening ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5" />}
            </button>
            <button
              onClick={handleSend}
              disabled={sending || !input.trim() || !selectedThreadId}
              className="px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-white text-xs font-semibold flex items-center gap-1.5"
            >
              <Send className="w-3.5 h-3.5" /> Send
            </button>
          </div>
        </div>
      </section>

      {/* Right Pane: Knowledge Base (Phase 2) */}
      {showKb && (
        <aside className="w-80 shrink-0 rounded-xl border border-slate-800 bg-slate-900/60 flex flex-col overflow-hidden">
          <div className="p-3 border-b border-slate-800 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-white flex items-center gap-1.5">
                <BookOpen className="w-3.5 h-3.5 text-emerald-400" /> Knowledge Base
                <span className="px-1.5 py-0.5 rounded-full bg-slate-800 text-[10px] text-slate-300 font-normal">
                  {kbDocs.length}
                </span>
              </span>
              <button
                onClick={handleSyncDownloads}
                disabled={kbSyncing}
                title="Index new or scanned PDFs from Mac ~/Downloads into the Shared Semantic KB"
                className="px-2 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/30 text-[10px] font-medium text-emerald-300 flex items-center gap-1 disabled:opacity-50"
              >
                <RefreshCw className={`w-2.5 h-2.5 ${kbSyncing ? 'animate-spin' : ''}`} />
                {kbSyncing ? 'Syncing…' : 'Sync Downloads'}
              </button>
            </div>
            <div className="grid grid-cols-4 gap-0.5 rounded-lg bg-slate-950 p-0.5 text-[10px] border border-slate-800">
              {(
                [
                  ['all', 'All'],
                  ['workspace', 'Workspace'],
                  ['global', 'Shared KB'],
                  ['bot', 'Mate'],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  onClick={() => setKbScopeType(key)}
                  className={`px-1.5 py-1 rounded font-medium transition ${
                    kbScopeType === key
                      ? 'bg-indigo-600 text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            {kbNotice && (
              <div className="px-2 py-1 rounded bg-emerald-500/10 border border-emerald-500/30 text-[10px] text-emerald-300 flex items-start justify-between gap-1">
                <span>{kbNotice}</span>
                <button onClick={() => setKbNotice('')} className="shrink-0">
                  <X className="w-3 h-3" />
                </button>
              </div>
            )}
          </div>

          {kbScopeType === 'bot' && (
            <div className="px-3 pt-2">
              <select
                value={kbBotId}
                onChange={(e) => setKbBotId(e.target.value)}
                className="w-full px-2 py-1 rounded bg-slate-950 border border-slate-700 text-xs"
              >
                {bots.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.avatar} @{b.id} ({b.name})
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="p-3 border-b border-slate-800 space-y-2">
            <div className="flex gap-1.5">
              <label className="flex-1 cursor-pointer px-2.5 py-1.5 rounded-lg bg-indigo-600/80 hover:bg-indigo-500 text-white text-xs text-center flex items-center justify-center gap-1 font-medium">
                <Paperclip className="w-3 h-3" />
                {kbUploading ? 'Indexing...' : 'Upload PDF/DOCX/MD'}
                <input
                  type="file"
                  multiple
                  accept=".pdf,.docx,.md,.txt,.csv,.json,.py,.html"
                  className="hidden"
                  onChange={(e) => {
                    handleFileUpload(e.target.files);
                    e.target.value = '';
                  }}
                />
              </label>
              <button
                onClick={() => setShowNoteForm((s) => !s)}
                className="px-2 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200"
              >
                + Note
              </button>
              <button
                onClick={() => setShowDriveForm((s) => !s)}
                className="px-2 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200"
              >
                Drive
              </button>
            </div>

            {showNoteForm && (
              <div className="p-2 rounded bg-slate-950 border border-slate-800 space-y-1.5">
                <input
                  value={noteTitle}
                  onChange={(e) => setNoteTitle(e.target.value)}
                  placeholder="Note title..."
                  className="w-full px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
                />
                <textarea
                  value={noteBody}
                  onChange={(e) => setNoteBody(e.target.value)}
                  placeholder="Paste handbook / SOP / guidelines..."
                  rows={3}
                  className="w-full px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
                />
                <button onClick={handleAddNote} className="w-full py-1 rounded bg-emerald-600 text-xs text-white font-semibold">
                  Save Note to Knowledge
                </button>
              </div>
            )}

            {showDriveForm && (
              <div className="p-2 rounded bg-slate-950 border border-slate-800 space-y-1.5">
                <input
                  value={driveFileId}
                  onChange={(e) => setDriveFileId(e.target.value)}
                  placeholder="Google Drive File ID..."
                  className="w-full px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs"
                />
                <button onClick={handleImportDrive} className="w-full py-1 rounded bg-sky-600 text-xs text-white font-semibold">
                  Import from Google Drive
                </button>
              </div>
            )}

            <div className="flex gap-1">
              <input
                value={kbSearchQ}
                onChange={(e) => setKbSearchQ(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleKbSearch()}
                placeholder="Test RAG search..."
                className="flex-1 px-2 py-1 rounded bg-slate-950 border border-slate-700 text-xs"
              />
              <button onClick={handleKbSearch} className="px-2 py-1 rounded bg-slate-800 text-slate-200">
                <Search className="w-3.5 h-3.5" />
              </button>
            </div>
            {kbDocs.length > 5 && (
              <input
                value={kbFilter}
                onChange={(e) => setKbFilter(e.target.value)}
                placeholder={`Filter ${kbDocs.length} documents by filename...`}
                className="w-full px-2 py-1 rounded bg-slate-950 border border-slate-800 text-[11px] text-slate-200 placeholder:text-slate-500"
              />
            )}
          </div>

          <div className="flex-1 overflow-y-auto p-3 space-y-2">
            {kbHits.length > 0 && (
              <div className="space-y-1.5 pb-2 border-b border-slate-800">
                <div className="flex items-center justify-between text-[11px] text-emerald-300 font-semibold">
                  <span>Search Matches ({kbHits.length})</span>
                  <button onClick={() => setKbHits([])} className="text-slate-400">
                    Clear
                  </button>
                </div>
                {kbHits.map((h) => (
                  <div key={h.chunk_id} className="p-2 rounded bg-slate-950 border border-emerald-500/20 text-[11px]">
                    <div className="font-semibold text-emerald-300">{h.citation}</div>
                    <div className="text-slate-300 line-clamp-3 mt-0.5">{h.snippet}</div>
                  </div>
                ))}
              </div>
            )}

            {filteredKbDocs.length === 0 ? (
              <div className="text-xs text-slate-500 text-center py-6">
                {kbDocs.length === 0
                  ? kbScopeType === 'global'
                    ? 'Shared Semantic KB is empty. Click "Sync Downloads" or run `kb index downloads`.'
                    : `No documents indexed in this ${kbScopeType === 'all' ? 'workspace' : kbScopeType} yet. Upload PDFs, DOCX, Markdown, or add notes.`
                  : `No documents match "${kbFilter}".`}
              </div>
            ) : (
              filteredKbDocs.map((d) => (
                <div
                  key={d.id}
                  className="p-2.5 rounded-lg border border-slate-800 bg-slate-950/70 space-y-1 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-medium text-slate-200 truncate" title={d.filename}>
                      {d.title}
                    </span>
                    <button
                      onClick={async () => {
                        try {
                          await api.deleteKnowledgeDoc(d.id);
                          await refreshKb();
                        } catch (err) {
                          setErrorMsg(err instanceof Error ? err.message : String(err));
                        }
                      }}
                      className="text-slate-500 hover:text-rose-400 shrink-0"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                  <div className="flex items-center justify-between text-[10px] text-slate-400 gap-1">
                    <span className="flex items-center gap-1 min-w-0 truncate">
                      {d.scope_type === 'global' && (
                        <span className="px-1 py-0.5 rounded bg-cyan-500/15 border border-cyan-500/30 text-cyan-300 text-[9px] shrink-0">
                          {d.embedded_count ? 'Nomic' : 'Shared KB'}
                        </span>
                      )}
                      <span className="truncate">
                        {d.source_type} • {d.chunk_count} chunks
                      </span>
                    </span>
                    <button
                      onClick={async () => {
                        try {
                          await api.toggleKnowledgeDoc(d.id, !d.enabled);
                          await refreshKb();
                        } catch (err) {
                          setErrorMsg(err instanceof Error ? err.message : String(err));
                        }
                      }}
                      className={`px-1.5 py-0.5 rounded font-semibold shrink-0 ${
                        d.enabled ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-500'
                      }`}
                    >
                      {d.enabled ? 'Active' : 'Muted'}
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </aside>
      )}
    </div>
  );
}
