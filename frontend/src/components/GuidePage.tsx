import { useEffect, useState } from 'react';
import { BookOpen, Award } from 'lucide-react';
import { api } from '../api';

const DOC_TABS = [
  { slug: 'user-guide', label: 'User Guide' },
  { slug: 'prerequisites', label: 'Prerequisites & Hardware Guide' },
  { slug: 'custom-tools', label: 'Custom Tools & Skills Guide' },
  { slug: 'readme', label: 'README & Overview' },
];

export function GuidePage() {
  const [slug, setSlug] = useState('user-guide');
  const [content, setContent] = useState('Loading documentation...');

  useEffect(() => {
    api
      .getDoc(slug)
      .then((d) => setContent(d.content))
      .catch((err) => setContent(`Could not load guide: ${err}`));
  }, [slug]);

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="rounded-xl bg-gradient-to-r from-indigo-950/70 to-slate-900 border border-indigo-500/30 p-5 flex items-start gap-4">
        <Award className="w-8 h-8 text-indigo-400 shrink-0 mt-0.5" />
        <div>
          <h1 className="text-xl font-bold text-white">Autobots v1.0.0 — Documentation &amp; Credits</h1>
          <p className="text-sm text-indigo-200 mt-1">
            Designed, Architected, and Created by <strong>Dr. Timothy Tok</strong> (<span className="font-mono">@drtim83</span>)
          </p>
          <p className="text-xs text-slate-400 mt-1">
            Merging OpenClaw's Markdown workspace &amp; proactive heartbeat ergonomics with Hermes's SQLite FTS5 memory, self-improving skills, MCP bridge, and dual-brain local llama.cpp + Gemini routing.
          </p>
        </div>
      </div>

      <div className="flex flex-wrap gap-2">
        {DOC_TABS.map((t) => (
          <button
            key={t.slug}
            onClick={() => setSlug(t.slug)}
            className={`px-3.5 py-2 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
              slug === t.slug
                ? 'bg-indigo-600 text-white'
                : 'bg-slate-900 text-slate-400 hover:text-white border border-slate-800'
            }`}
          >
            <BookOpen className="w-3.5 h-3.5" /> {t.label}
          </button>
        ))}
      </div>

      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-6">
        <pre className="whitespace-pre-wrap font-sans text-sm text-slate-200 leading-relaxed">
          {content}
        </pre>
      </div>
    </div>
  );
}
