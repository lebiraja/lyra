import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Drawer } from '@/components/ui/Drawer';
import { Tabs } from '@/components/ui/Tabs';
import { TamilText } from '@/components/ui/TamilText';
import { Toggle } from '@/components/ui/Toggle';
import {
  api,
  tryRequest,
  type ArchiveSettings,
  type ArchiveTurn,
  type BrainEgressResponse,
  type Episode,
  type LyraSelfItem,
  type MemoryFact,
  type OpenLoop,
  type PatternsResponse,
  type ProfileResponse,
} from '@/lib/api';

type NotebookTab = 'about' | 'recently' | 'patterns' | 'threads' | 'lyra' | 'settings';

const TABS: readonly { id: NotebookTab; label: string }[] = [
  { id: 'about', label: 'about you' },
  { id: 'recently', label: 'recently' },
  { id: 'patterns', label: 'patterns' },
  { id: 'threads', label: 'threads' },
  { id: 'lyra', label: 'lyra' },
  { id: 'settings', label: 'settings' },
];

export interface NotebookDrawerProps {
  open: boolean;
  onClose: () => void;
}

export function NotebookDrawer({ open, onClose }: NotebookDrawerProps) {
  const [tab, setTab] = useState<NotebookTab>('about');
  const [offlineNote, setOfflineNote] = useState(false);

  const [profile, setProfile] = useState<ProfileResponse>({ sections: [] });
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [editingFactId, setEditingFactId] = useState<string | null>(null);
  const [factDraft, setFactDraft] = useState('');

  const [episodes, setEpisodes] = useState<Episode[]>([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<ArchiveTurn[]>([]);

  const [patterns, setPatterns] = useState<PatternsResponse>({ routines: [], insights: [] });
  const [openLoops, setOpenLoops] = useState<OpenLoop[]>([]);
  const [lyraSelf, setLyraSelf] = useState<LyraSelfItem[]>([]);

  const [archiveSettings, setArchiveSettings] = useState<ArchiveSettings>({
    archive_audio: false,
    archive_audio_days: 365,
  });
  const [egress, setEgress] = useState<BrainEgressResponse>({
    enabled: true,
    provider: 'anthropic',
    totals: { calls: 0, bytes_out: 0, tokens_in: 0, tokens_out: 0, cost_estimate: 0 },
    calls: [],
  });
  const [confirmForget, setConfirmForget] = useState(false);

  const loadTab = useCallback(async (activeTab: NotebookTab) => {
    setOfflineNote(false);
    if (activeTab === 'about') {
      const [pRes, fRes] = await Promise.all([
        tryRequest(() => api.getProfile(), { sections: [] }),
        tryRequest(() => api.listFacts({ status: 'active' }), []),
      ]);
      setProfile(pRes.data);
      setFacts(fRes.data);
      if (!pRes.available && !fRes.available) setOfflineNote(true);
    } else if (activeTab === 'recently') {
      const eRes = await tryRequest(() => api.listEpisodes(), []);
      setEpisodes(eRes.data);
      if (!eRes.available) setOfflineNote(true);
    } else if (activeTab === 'patterns') {
      const pRes = await tryRequest(() => api.getPatterns(), { routines: [], insights: [] });
      setPatterns(pRes.data);
      if (!pRes.available) setOfflineNote(true);
    } else if (activeTab === 'threads') {
      const lRes = await tryRequest(() => api.listOpenLoops(), []);
      setOpenLoops(lRes.data);
      if (!lRes.available) setOfflineNote(true);
    } else if (activeTab === 'lyra') {
      const sRes = await tryRequest(() => api.getLyraSelf(), []);
      setLyraSelf(sRes.data);
      if (!sRes.available) setOfflineNote(true);
    } else if (activeTab === 'settings') {
      const [egRes, arRes] = await Promise.all([
        tryRequest(() => api.getBrainEgress(), {
          enabled: true,
          provider: 'anthropic',
          totals: { calls: 0, bytes_out: 0, tokens_in: 0, tokens_out: 0, cost_estimate: 0 },
          calls: [],
        }),
        tryRequest(() => api.getArchiveSettings(), {
          archive_audio: false,
          archive_audio_days: 365,
        }),
      ]);
      setEgress(egRes.data);
      setArchiveSettings(arRes.data);
      if (!egRes.available && !arRes.available) setOfflineNote(true);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void loadTab(tab);
    } else {
      setConfirmForget(false);
    }
  }, [open, tab, loadTab]);

  const handleSaveFact = async (id: string) => {
    const trimmed = factDraft.trim();
    if (!trimmed) return;
    await api.patchFact(id, { object: trimmed }).catch(() => undefined);
    setFacts((prev) => prev.map((f) => (f.id === id ? { ...f, object: trimmed } : f)));
    setEditingFactId(null);
  };

  const handleDeleteFact = async (id: string) => {
    await api.deleteFact(id).catch(() => undefined);
    setFacts((prev) => prev.filter((f) => f.id !== id));
  };

  const handleSearchArchive = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) {
      setSearchResults([]);
      return;
    }
    const res = await tryRequest(() => api.searchArchive(searchQuery.trim()), []);
    setSearchResults(res.data);
  };

  const handleToggleBrain = async (enabled: boolean) => {
    setEgress((prev) => ({ ...prev, enabled }));
    const res = await tryRequest(() => api.setBrainEnabled(enabled), { enabled });
    setEgress((prev) => ({ ...prev, enabled: res.data.enabled }));
  };

  const handleToggleArchiveAudio = async (archive_audio: boolean) => {
    setArchiveSettings((prev) => ({ ...prev, archive_audio }));
    await tryRequest(
      () => api.patchArchiveSettings({ archive_audio }),
      { ...archiveSettings, archive_audio }
    );
  };

  const handleForgetAll = async () => {
    await api.forget('all', false).catch(() => undefined);
    setFacts([]);
    setEpisodes([]);
    setOpenLoops([]);
    setConfirmForget(false);
  };

  return (
    <Drawer open={open} onClose={onClose} side="right" title="notebook">
      <Tabs items={TABS} value={tab} onChange={setTab} />

      {offlineNote && (
        <p className="mt-3 text-xs text-ink-faint italic">
          endpoint unavailable yet — showing empty state.
        </p>
      )}

      <div className="mt-4 space-y-5 text-sm">
        {tab === 'about' && (
          <>
            {profile.summary && (
              <p className="font-serif text-base leading-relaxed text-ink">
                <TamilText text={profile.summary} />
              </p>
            )}
            {profile.sections.map((sec) => (
              <section key={sec.title} className="space-y-1.5">
                <h3 className="text-xs text-ink-faint">{sec.title}</h3>
                {sec.items.map((item) => (
                  <div key={item.id} className="border-l border-room-line pl-2.5">
                    <p className="text-ink">
                      <TamilText text={item.text} />
                    </p>
                    {item.source_label && (
                      <p className="text-[11px] text-ink-faint">{item.source_label}</p>
                    )}
                  </div>
                ))}
              </section>
            ))}

            <section className="space-y-2">
              <h3 className="text-xs text-ink-faint">facts</h3>
              {facts.length === 0 && (
                <p className="text-xs text-ink-faint">nothing noted yet.</p>
              )}
              {facts.map((fact) => (
                <div key={fact.id} className="border-b border-room-line/60 pb-2">
                  {editingFactId === fact.id ? (
                    <div className="flex items-center gap-2">
                      <input
                        value={factDraft}
                        onChange={(e) => setFactDraft(e.target.value)}
                        className="flex-1 rounded border border-room-line bg-room px-2 py-1 text-xs text-ink"
                      />
                      <Button size="sm" onClick={() => void handleSaveFact(fact.id)}>
                        save
                      </Button>
                    </div>
                  ) : (
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-ink">
                          <span className="text-ink-dim">{fact.predicate}: </span>
                          <TamilText text={fact.object} />
                        </p>
                        {fact.source_label && (
                          <p className="text-[11px] text-ink-faint">{fact.source_label}</p>
                        )}
                      </div>
                      <div className="flex shrink-0 gap-2 text-[11px] text-ink-faint">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingFactId(fact.id);
                            setFactDraft(fact.object);
                          }}
                          className="hover:text-ink"
                        >
                          edit
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDeleteFact(fact.id)}
                          className="hover:text-ember"
                        >
                          forget
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </section>
          </>
        )}

        {tab === 'recently' && (
          <>
            <form onSubmit={(e) => void handleSearchArchive(e)} className="flex gap-2">
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="search archive…"
                className="flex-1 rounded border border-room-line bg-room px-2.5 py-1 text-xs text-ink placeholder:text-ink-faint"
              />
              <Button size="sm" type="submit">
                find
              </Button>
            </form>

            {searchResults.length > 0 && (
              <section className="space-y-2">
                <h3 className="text-xs text-ink-faint">matches</h3>
                {searchResults.map((turn) => (
                  <div key={turn.turn_id} className="border-l border-ember-soft pl-2.5 text-xs">
                    <p className="text-ink">
                      <TamilText text={turn.text} />
                    </p>
                    <p className="text-[11px] text-ink-faint">{turn.created_at}</p>
                  </div>
                ))}
              </section>
            )}

            <section className="space-y-2">
              <h3 className="text-xs text-ink-faint">episodes</h3>
              {episodes.length === 0 && (
                <p className="text-xs text-ink-faint">no episodes recorded yet.</p>
              )}
              {episodes.map((ep) => (
                <div key={ep.id} className="border-b border-room-line/60 pb-2">
                  <p className="text-ink">
                    <TamilText text={ep.summary} />
                  </p>
                  <p className="text-[11px] text-ink-faint">
                    {ep.created_at}
                    {ep.mood ? ` · ${ep.mood}` : ''}
                  </p>
                </div>
              ))}
            </section>
          </>
        )}

        {tab === 'patterns' && (
          <>
            <section className="space-y-2">
              <h3 className="text-xs text-ink-faint">routines</h3>
              {patterns.routines.length === 0 && (
                <p className="text-xs text-ink-faint">none detected yet.</p>
              )}
              {patterns.routines.map((r) => (
                <div key={r.id} className="border-l border-room-line pl-2.5">
                  <p className="text-ink">{r.label}</p>
                  {r.cadence && <p className="text-[11px] text-ink-faint">{r.cadence}</p>}
                </div>
              ))}
            </section>

            <section className="space-y-2">
              <h3 className="text-xs text-ink-faint">insights</h3>
              {patterns.insights.length === 0 && (
                <p className="text-xs text-ink-faint">no insights yet.</p>
              )}
              {patterns.insights.map((ins) => (
                <div key={ins.id} className="flex items-start justify-between gap-2 border-b border-room-line/60 pb-2">
                  <p className="text-ink">
                    <TamilText text={ins.text} />
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      void api.dismissInsight(ins.id).catch(() => undefined);
                      setPatterns((prev) => ({
                        ...prev,
                        insights: prev.insights.filter((i) => i.id !== ins.id),
                      }));
                    }}
                    className="shrink-0 text-[11px] text-ink-faint hover:text-ember"
                  >
                    dismiss
                  </button>
                </div>
              ))}
            </section>
          </>
        )}

        {tab === 'threads' && (
          <section className="space-y-2">
            {openLoops.length === 0 && (
              <p className="text-xs text-ink-faint">no open threads.</p>
            )}
            {openLoops.map((loop) => (
              <div key={loop.id} className="flex items-start justify-between gap-2 border-b border-room-line/60 pb-2">
                <div>
                  <p className="text-ink">
                    <TamilText text={loop.text} />
                  </p>
                  <p className="text-[11px] text-ink-faint">
                    {loop.kind}
                    {loop.due_hint ? ` · ${loop.due_hint}` : ''}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    void api.updateOpenLoop(loop.id, 'closed').catch(() => undefined);
                    setOpenLoops((prev) => prev.filter((l) => l.id !== loop.id));
                  }}
                  className="shrink-0 text-[11px] text-ink-faint hover:text-ember"
                >
                  close
                </button>
              </div>
            ))}
          </section>
        )}

        {tab === 'lyra' && (
          <section className="space-y-2">
            {lyraSelf.length === 0 && (
              <p className="text-xs text-ink-faint">canon loads from lyra_self when backend is wired.</p>
            )}
            {lyraSelf.map((item) => (
              <div key={item.id} className="border-l border-room-line pl-2.5">
                <p className="text-ink">
                  <TamilText text={item.text} />
                </p>
                <p className="text-[11px] text-ink-faint">{item.category}</p>
              </div>
            ))}
          </section>
        )}

        {tab === 'settings' && (
          <div className="space-y-6">
            <section className="space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-ink">brain API egress</p>
                  <p className="text-xs text-ink-faint">
                    provider: {egress.provider} · kill switch stops all outbound calls
                  </p>
                </div>
                <Toggle
                  checked={egress.enabled}
                  onChange={(val) => void handleToggleBrain(val)}
                  label="Brain API enabled"
                />
              </div>

              <div className="border-t border-room-line pt-2 text-xs text-ink-dim">
                <p>
                  calls: {egress.totals.calls} · bytes out: {egress.totals.bytes_out} · tokens:{' '}
                  {egress.totals.tokens_in} in / {egress.totals.tokens_out} out
                </p>
                <p className="mt-0.5 text-ink-faint">
                  estimated cost: ${egress.totals.cost_estimate.toFixed(4)}
                  {egress.totals.daily_usd_cap != null
                    ? ` / $${egress.totals.daily_usd_cap.toFixed(2)} daily cap`
                    : ''}
                </p>
              </div>

              <div className="max-h-48 space-y-1.5 overflow-y-auto border-t border-room-line pt-2">
                <h4 className="text-xs text-ink-faint">last 50 calls</h4>
                {egress.calls.length === 0 && (
                  <p className="text-xs text-ink-faint">no egress calls logged.</p>
                )}
                {egress.calls.slice(0, 50).map((c, idx) => (
                  <div
                    key={`${c.ts}-${idx}`}
                    className="flex items-center justify-between text-[11px] text-ink-dim"
                  >
                    <span className="truncate">
                      {c.purpose} · {c.model}
                    </span>
                    <span className="shrink-0 text-ink-faint">
                      {c.tokens_in}+{c.tokens_out} tok · ${c.cost_estimate.toFixed(4)}
                    </span>
                  </div>
                ))}
              </div>
            </section>

            <section className="flex items-center justify-between border-t border-room-line pt-4">
              <div>
                <p className="text-sm text-ink">audio archive</p>
                <p className="text-xs text-ink-faint">
                  keep local Opus clips ({archiveSettings.archive_audio_days}d retention)
                </p>
              </div>
              <Toggle
                checked={archiveSettings.archive_audio}
                onChange={(val) => void handleToggleArchiveAudio(val)}
                label="Archive audio locally"
              />
            </section>

            <section className="border-t border-room-line pt-4">
              {!confirmForget ? (
                <Button variant="outline" size="sm" onClick={() => setConfirmForget(true)}>
                  forget everything…
                </Button>
              ) : (
                <div className="space-y-2">
                  <p className="text-xs text-ember">
                    this deletes all memory layers and cannot be undone.
                  </p>
                  <div className="flex gap-2">
                    <Button variant="ember" size="sm" onClick={() => void handleForgetAll()}>
                      confirm forget all
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setConfirmForget(false)}>
                      cancel
                    </Button>
                  </div>
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </Drawer>
  );
}
