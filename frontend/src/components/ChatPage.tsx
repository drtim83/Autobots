import { useCallback, useEffect, useState } from 'react';
import { Send, ShieldAlert, Check, X, Terminal, RotateCcw, Mic, MicOff } from 'lucide-react';
import { api } from '../api';
import { useVoiceInput } from '../hooks/useVoiceInput';
import type { ApprovalItem, Bot } from '../types';

interface ChatMsg {
  role: string;
  content: string;
  model_used?: string;
  tool_calls?: Array<{ tool: string; status: string; output: string }>;
}

export function ChatPage({ approvals, onRefreshApprovals }: { approvals: ApprovalItem[]; onRefreshApprovals: () => void }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [botId, setBotId] = useState('optimus');
  const [policyOverride, setPolicyOverride] = useState('');
  const [sessionId, setSessionId] = useState<string | undefined>(undefined);
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);

  const appendVoice = useCallback((text: string) => {
    setInput((prev) => {
      if (!prev) return text;
      return /\s$/.test(prev) ? `${prev}${text}` : `${prev} ${text}`;
    });
  }, []);
  const voice = useVoiceInput({ onFinalTranscript: appendVoice });

  const loadRecentSession = async (targetBotId: string) => {
    try {
      const sRes = await api.listSessions(targetBotId);
      const latest = sRes.sessions.find((s) => s.channel === 'web') || sRes.sessions[0];
      if (latest?.id) {
        setSessionId(latest.id);
        const mRes = await api.listMessages(latest.id);
        setMessages(
          mRes.messages.map((m) => ({
            role: String(m.role || 'assistant'),
            content: String(m.content || ''),
            model_used: m.model_used ? String(m.model_used) : undefined,
            tool_calls: (m.tool_calls as ChatMsg['tool_calls']) || [],
          })),
        );
      } else {
        setSessionId(undefined);
        setMessages([]);
      }
    } catch {
      setSessionId(undefined);
      setMessages([]);
    }
  };

  useEffect(() => {
    api.listBots().then((r) => {
      setBots(r.bots);
      const initial = r.bots.some((b) => b.id === botId) ? botId : r.bots[0]?.id || 'optimus';
      setBotId(initial);
      loadRecentSession(initial);
    });
  }, []);

  const handleSend = async () => {
    if (voice.listening) voice.stop();
    if (!input.trim() || sending) return;
    const text = input.trim();
    setInput('');
    setMessages((prev) => [...prev, { role: 'user', content: text }]);
    setSending(true);
    try {
      const res = await api.chat(botId, text, sessionId, policyOverride || undefined);
      setSessionId(res.session_id);
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: res.text,
          model_used: `${res.provider}:${res.model_used}`,
          tool_calls: res.tool_calls as ChatMsg['tool_calls'],
        },
      ]);
    } catch (err) {
      setMessages((prev) => [...prev, { role: 'assistant', content: `Error: ${err}` }]);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="space-y-4 max-w-5xl h-full flex flex-col">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">Live Bot Console &amp; Approvals</h1>
          <p className="text-sm text-slate-400">Test bots directly on your Mac with full tool execution traces.</p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={botId}
            onChange={(e) => {
              const next = e.target.value;
              setBotId(next);
              loadRecentSession(next);
            }}
            className="rounded-lg bg-slate-900 border border-slate-700 px-3 py-1.5 text-sm text-white"
          >
            {bots.map((b) => (
              <option key={b.id} value={b.id}>
                {b.avatar} {b.name} (@{b.id})
              </option>
            ))}
          </select>
          <select
            value={policyOverride}
            onChange={(e) => setPolicyOverride(e.target.value)}
            className="rounded-lg bg-slate-900 border border-slate-700 px-3 py-1.5 text-sm text-white"
          >
            <option value="">Bot Default Routing</option>
            <option value="local">Force Local (llama.cpp)</option>
            <option value="flash">Force Gemini Flash</option>
            <option value="pro">Force Gemini Pro</option>
          </select>
          <button
            onClick={() => {
              setSessionId(undefined);
              setMessages([]);
            }}
            title="Start a fresh conversation thread"
            className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1"
          >
            <RotateCcw className="w-3.5 h-3.5" /> New Chat
          </button>
        </div>
      </div>

      {/* Pending Approval Banner */}
      {approvals.length > 0 && (
        <div className="space-y-2">
          {approvals.map((a) => (
            <div
              key={a.id}
              className="rounded-xl bg-amber-950/50 border border-amber-500/40 p-4 flex flex-wrap items-center justify-between gap-3"
            >
              <div className="flex items-start gap-3">
                <ShieldAlert className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
                <div>
                  <div className="text-sm font-semibold text-amber-200">
                    @{a.bot_id} requests approval for <code className="font-mono">{a.tool_name}</code>
                  </div>
                  <div className="text-xs text-amber-300/90 mt-0.5">{a.reason}</div>
                  <pre className="text-[11px] font-mono text-slate-300 mt-1">{a.arguments_json}</pre>
                </div>
              </div>
              <div className="flex gap-2">
                <button
                  onClick={() => api.approve(a.id).then(onRefreshApprovals)}
                  className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white flex items-center gap-1"
                >
                  <Check className="w-3.5 h-3.5" /> Approve
                </button>
                <button
                  onClick={() => api.deny(a.id).then(onRefreshApprovals)}
                  className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-semibold text-white flex items-center gap-1"
                >
                  <X className="w-3.5 h-3.5" /> Deny
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Messages */}
      <div className="flex-1 min-h-[380px] max-h-[60vh] overflow-y-auto rounded-xl bg-slate-900/70 border border-slate-800 p-4 space-y-4">
        {messages.length === 0 && (
          <p className="text-sm text-slate-500 text-center py-12">
            Start chatting with @{botId}. You can also command your bots from Telegram!
          </p>
        )}
        {messages.map((m, idx) => (
          <div
            key={idx}
            className={`rounded-xl p-3.5 ${
              m.role === 'user'
                ? 'bg-indigo-600/20 border border-indigo-500/30 ml-12'
                : 'bg-slate-950 border border-slate-800 mr-12'
            }`}
          >
            <div className="flex justify-between text-[11px] text-slate-400 mb-1">
              <span className="font-semibold">{m.role === 'user' ? 'You' : `@${botId}`}</span>
              {m.model_used && <span className="font-mono text-indigo-300">{m.model_used}</span>}
            </div>
            <pre className="whitespace-pre-wrap font-sans text-sm text-slate-100 leading-relaxed">
              {m.content}
            </pre>
            {m.tool_calls && m.tool_calls.length > 0 && (
              <div className="mt-3 pt-2 border-t border-slate-800 space-y-1.5">
                {m.tool_calls.map((tc, tIdx) => (
                  <div key={tIdx} className="text-xs bg-slate-900 rounded p-2 border border-slate-800">
                    <div className="flex items-center gap-1.5 font-mono text-emerald-300">
                      <Terminal className="w-3 h-3" /> {tc.tool} [{tc.status}]
                    </div>
                    <pre className="text-[11px] text-slate-400 mt-1 whitespace-pre-wrap max-h-24 overflow-auto">
                      {tc.output}
                    </pre>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Voice Status / Error */}
      {(voice.listening || voice.error) && (
        <div
          className={`px-3 py-1.5 rounded-lg text-xs flex items-center justify-between gap-2 border ${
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
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      )}

      {/* Input */}
      <div className="flex gap-2">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleSend()}
          placeholder={`Message @${botId}...`}
          className="flex-1 rounded-xl bg-slate-900 border border-slate-700 px-4 py-2.5 text-sm text-white"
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
          className={`px-3.5 py-2.5 rounded-xl border text-sm flex items-center justify-center transition disabled:opacity-40 ${
            voice.listening
              ? 'bg-red-600 hover:bg-red-500 border-red-400 text-white animate-pulse'
              : 'bg-slate-800 hover:bg-slate-700 border-slate-700 text-slate-200'
          }`}
        >
          {voice.listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
        </button>
        <button
          onClick={handleSend}
          disabled={sending || !input.trim()}
          className="px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-sm font-semibold text-white flex items-center gap-2"
        >
          <Send className="w-4 h-4" /> {sending ? 'Thinking...' : 'Send'}
        </button>
      </div>
    </div>
  );
}
