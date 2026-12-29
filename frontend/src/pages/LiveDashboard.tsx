import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import cytoscape from 'cytoscape';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Boxes,
  Briefcase,
  Database,
  GitBranch,
  Loader2,
  LogOut,
  Network,
  RefreshCw,
  Search,
  Shield,
  Upload,
} from 'lucide-react';
import { useAuth } from '../auth/useAuth';
import {
  api,
  ActiveDatasetStatus,
  AlertDetailResponse,
  AlertSummary,
  AlertsPageResponse,
  AnalysisStatusResponse,
  CaseDetail,
  CaseDecision,
  CasePage,
  ClusterProfilesResponse,
  DatasetStatsResponse,
  DatasetUploadResponse,
  GraphLink,
  GraphSubgraphResponse,
  ModelMetricsResponse,
  PatternPageResponse,
  RealDataResultsResponse,
  SparseExpansionResponse,
  WalletInvestigationResponse,
} from '../lib/api';

type View = 'overview' | 'alerts' | 'investigation' | 'graph' | 'clusters' | 'patterns' | 'datasets' | 'models' | 'cases';

const navigation: Array<{ id: View; label: string; icon: typeof Activity }> = [
  { id: 'overview', label: 'Overview', icon: BarChart3 },
  { id: 'alerts', label: 'Alerts', icon: AlertTriangle },
  { id: 'investigation', label: 'Investigate', icon: Search },
  { id: 'graph', label: 'Link analysis', icon: Network },
  { id: 'clusters', label: 'Clusters', icon: Boxes },
  { id: 'patterns', label: 'Patterns', icon: GitBranch },
  { id: 'datasets', label: 'Datasets', icon: Database },
  { id: 'models', label: 'Model reports', icon: Activity },
  { id: 'cases', label: 'Cases', icon: Briefcase },
];

const panelClass = 'rounded-2xl border border-slate-200 bg-white p-5 shadow-sm';
const buttonClass = 'rounded-lg bg-emerald-950 px-4 py-2 text-sm font-bold text-white hover:bg-emerald-900 disabled:cursor-not-allowed disabled:opacity-50';
const controlClass = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900';

function SourceLabel({ source }: { source?: string | null }) {
  return <span className="inline-flex rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700">Data source: {source || 'unavailable'}</span>;
}

function ErrorMessage({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
      <span>{message}</span>
      {retry && <button className="font-bold underline" onClick={retry}>Retry</button>}
    </div>
  );
}

function EmptyState({ children }: { children: string }) {
  return <p className="rounded-xl border border-dashed border-slate-300 p-6 text-sm text-slate-600">{children}</p>;
}

function formatCount(value?: number | null): string {
  return value === undefined || value === null ? '—' : value.toLocaleString();
}

function Overview({ source, stats, active, analysis, error, refresh }: {
  source?: string | null;
  stats: DatasetStatsResponse | null;
  active: ActiveDatasetStatus | null;
  analysis: AnalysisStatusResponse | null;
  error: string | null;
  refresh: () => void;
}) {
  const measurements = [
    ['Transactions', stats?.transactions],
    ['Wallets', stats?.wallets],
    ['Network observations', stats?.network_observations],
    ['High-priority leads', analysis?.has_analysis ? analysis.high_risk_leads : null],
  ];
  return (
    <div className="space-y-5">
      <header>
        <p className="text-xs font-bold uppercase tracking-[0.2em] text-orange-700">Live analysis</p>
        <h1 className="mt-1 text-3xl font-black text-emerald-950">Investigation overview</h1>
        <p className="mt-2 text-sm text-slate-600">Computed from the active local dataset. Correlation is context, not identity.</p>
        <div className="mt-3"><SourceLabel source={source} /></div>
      </header>
      {error && <ErrorMessage message={error} retry={refresh} />}
      {!stats && !error ? <div className={panelClass}><Loader2 className="h-5 w-5 animate-spin" /></div> : null}
      {stats?.status === 'no_data' && <EmptyState>No normalized dataset is available. Import a CSV, JSON, or XML file to begin.</EmptyState>}
      {stats && stats.status !== 'no_data' && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {measurements.map(([label, value]) => (
            <section className={panelClass} key={String(label)}>
              <p className="text-xs font-bold uppercase tracking-wide text-slate-500">{label}</p>
              <p className="mt-2 text-3xl font-black text-emerald-950">{formatCount(value as number | undefined)}</p>
              <p className="mt-2"><SourceLabel source={source} /></p>
            </section>
          ))}
          <section className={`${panelClass} sm:col-span-2 xl:col-span-4`}>
            <h2 className="font-bold text-slate-900">Observed dataset</h2>
            <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-3">
              <div><dt className="text-slate-500">File</dt><dd className="break-all font-medium">{active?.filename || 'Unavailable'}</dd></div>
              <div><dt className="text-slate-500">Observed amount</dt><dd className="font-medium">{stats.total_btc.toLocaleString(undefined, { maximumFractionDigits: 8 })} BTC</dd></div>
              <div><dt className="text-slate-500">Time range</dt><dd className="font-medium">{stats.time_range.start || 'Unknown'} — {stats.time_range.end || 'Unknown'}</dd></div>
            </dl>
          </section>
        </div>
      )}
    </div>
  );
}

function AlertEvidence({ detail, loading, error, onExpand, expansion, expanding, expansionError }: {
  detail: AlertDetailResponse | null;
  loading: boolean;
  error: string | null;
  onExpand: () => void;
  expansion: SparseExpansionResponse | null;
  expanding: boolean;
  expansionError: string | null;
}) {
  if (loading) return <div className={panelClass}><Loader2 className="h-5 w-5 animate-spin" /></div>;
  if (error) return <ErrorMessage message={error} />;
  if (!detail) return <EmptyState>Select an alert to inspect its evidence.</EmptyState>;

  const ledger = detail.evidence_ledger;
  const groups = [
    ['Behavioural', ledger?.behavioural ?? []],
    ['Structural', ledger?.structural ?? []],
    ['Network / contextual', ledger?.network_contextual ?? []],
  ] as const;
  const contributions = detail.explanation?.top_contributions ?? [];
  return (
    <div className="space-y-4">
      <section className={panelClass}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-xs font-bold uppercase tracking-wider text-orange-700">Investigative lead — not proof</p>
            <h2 className="mt-1 break-all font-mono text-lg font-bold">{detail.wallet_address}</h2>
            <p className="mt-1 text-sm text-slate-600">Priority {detail.risk_score.toFixed(1)} / 100 · confidence {detail.confidence === undefined || detail.confidence === null ? 'Unavailable' : `${(detail.confidence * 100).toFixed(0)}%`} · {detail.risk_level} · anomaly percentile {detail.anomaly_percentile === undefined ? 'Unavailable' : detail.anomaly_percentile.toFixed(1)}</p>
          </div>
          <button className={buttonClass} onClick={onExpand} disabled={expanding}>{expanding ? 'Expanding…' : 'Run bounded expansion'}</button>
        </div>
        <p className="mt-3 text-sm text-slate-600">{detail.how_to_read_this || 'Signals are inferred from the observed dataset and do not establish identity or intent.'}</p>
        <div className="mt-3"><SourceLabel source={detail.provenance?.data_source} /></div>
      </section>

      <section className={panelClass}>
        <h3 className="font-bold">Why prioritized</h3>
        {detail.reasons.length ? <ul className="mt-3 list-disc space-y-2 pl-5 text-sm">{detail.reasons.map((item, index) => <li key={`${item.feature}-${index}`}>{item.explanation}</li>)}</ul> : <EmptyState>No reason details were returned.</EmptyState>}
        <h3 className="mt-5 font-bold">SHAP contributions</h3>
        {detail.explanation?.status === 'available' && contributions.length ? (
          <div className="mt-3 space-y-2">
            {contributions.slice(0, 8).map((item) => (
              <div key={item.feature} className="grid grid-cols-[minmax(8rem,1fr)_2fr_auto] items-center gap-3 text-xs">
                <span className="truncate">{item.feature}</span>
                <span className="h-2 overflow-hidden rounded bg-slate-100"><span className={`block h-full ${item.shap >= 0 ? 'bg-orange-600' : 'bg-sky-600'}`} style={{ width: `${Math.min(100, Math.abs(item.shap) * 100)}%` }} /></span>
                <span className="font-mono">{item.shap >= 0 ? '+' : ''}{item.shap.toFixed(4)}</span>
              </div>
            ))}
          </div>
        ) : <p className="mt-2 text-sm text-slate-600">{detail.explanation?.deviation_label || 'Model explanation not evaluated for this lead.'}</p>}
      </section>

      <section className="grid gap-4 lg:grid-cols-3">
        {groups.map(([name, items]) => (
          <div className={panelClass} key={name}>
            <h3 className="font-bold">{name}</h3>
            {items.length ? <ul className="mt-3 space-y-3 text-sm">{items.map((item) => <li key={item.id} className="border-t border-slate-100 pt-2"><p>{item.statement}</p><p className="mt-1 text-xs text-slate-500">{item.evidence_type} · confidence {item.confidence.toFixed(2)}{item.source_txids.length ? ` · ${item.source_txids.length} source transaction(s)` : ''}</p></li>)}</ul> : <p className="mt-2 text-sm text-slate-500">No evidence returned for this group.</p>}
          </div>
        ))}
      </section>

      <section className={panelClass}>
        <h3 className="font-bold">Evidence sufficiency: {detail.sufficiency?.label ?? 'Unavailable'} ({detail.sufficiency ? (detail.sufficiency.score * 100).toFixed(0) : '—'}%)</h3>
        <p className="mt-1 text-sm text-slate-600">This indicates evidence coverage, not confidence in identity.</p>
        <h3 className="mt-4 font-bold">Blind spots</h3>
        {detail.blind_spots?.length ? <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">{detail.blind_spots.map((item) => <li key={item.code}>{item.text} — {item.reason}</li>)}</ul> : <p className="mt-2 text-sm text-slate-500">No blind-spot items were returned.</p>}
        <details className="mt-4"><summary className="cursor-pointer font-bold">Provenance</summary><pre className="mt-2 overflow-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify(detail.provenance ?? {}, null, 2)}</pre></details>
      </section>
      {expansionError && <ErrorMessage message={expansionError} />}
      {expansion && (
        <section className={panelClass}>
          <h3 className="font-bold">Bounded context expansion</h3>
          <p className="mt-2 text-sm">Inspected {expansion.expansion_log.nodes_inspected} nodes and {expansion.expansion_log.edges_inspected} edges; added {expansion.expansion_log.added_neighbors.length} neighbours. Stop reason: {expansion.expansion_log.stop_reason}.</p>
          <p className="mt-2 text-sm">Priority {expansion.previous_priority.toFixed(1)} → {expansion.new_priority.toFixed(1)}. Counterfactual delta: {expansion.counterfactual.all_top_k_delta.toFixed(2)}; fragile lead: {expansion.fragile ? 'yes' : 'no'}.</p>
          <p className="mt-2 text-sm">Transaction DNA: {expansion.dna.explanation} {expansion.dna.similarity === null ? '' : `Similarity ${expansion.dna.similarity.toFixed(2)}.`}</p>
          <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">{expansion.next_best_actions.map((item) => <li key={item.evidence_item_id}>{item.action} — {item.justification}</li>)}</ul>
          <p className="mt-3 text-xs font-semibold text-orange-800">{expansion.how_to_read_this}</p>
        </section>
      )}
    </div>
  );
}

function AlertsView({ source, walletToInvestigate }: { source?: string | null; walletToInvestigate: (wallet: string) => void }) {
  const [page, setPage] = useState<AlertsPageResponse | null>(null);
  const [selected, setSelected] = useState<AlertSummary | null>(null);
  const [detail, setDetail] = useState<AlertDetailResponse | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [expansion, setExpansion] = useState<SparseExpansionResponse | null>(null);
  const [expanding, setExpanding] = useState(false);
  const [expansionError, setExpansionError] = useState<string | null>(null);
  const [riskLevel, setRiskLevel] = useState('');
  const [pattern, setPattern] = useState('');
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setPage(await api.listAlerts({ limit: 25, offset, risk_level: riskLevel || undefined, pattern: pattern || undefined }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to load alerts.');
    } finally {
      setLoading(false);
    }
  }, [offset, pattern, riskLevel]);
  useEffect(() => { void load(); }, [load]);

  async function selectAlert(alert: AlertSummary) {
    setSelected(alert);
    setDetail(null);
    setExpansion(null);
    setDetailLoading(true);
    setDetailError(null);
    try {
      setDetail(await api.getAlertDetails(alert.alert_id));
    } catch (reason) {
      setDetailError(reason instanceof Error ? reason.message : 'Unable to load alert detail.');
    } finally {
      setDetailLoading(false);
    }
  }

  async function expand() {
    if (!selected) return;
    setExpanding(true);
    setExpansionError(null);
    try {
      setExpansion(await api.expandWallet(selected.wallet_address));
    } catch (reason) {
      setExpansionError(reason instanceof Error ? reason.message : 'Unable to expand this lead.');
    } finally {
      setExpanding(false);
    }
  }

  return (
    <div className="space-y-5">
      <header><h1 className="text-3xl font-black text-emerald-950">Ranked investigative leads</h1><p className="mt-2 text-sm text-slate-600">Filters run on the backend; each page preserves global priority order.</p><div className="mt-3"><SourceLabel source={page?.data_source ?? source} /></div></header>
      {error && <ErrorMessage message={error} retry={() => void load()} />}
      <section className={panelClass}>
        <div className="flex flex-wrap gap-3">
          <select className={controlClass} value={riskLevel} onChange={(event) => { setRiskLevel(event.target.value); setOffset(0); }} aria-label="Filter by risk">
            <option value="">All risk levels</option><option>CRITICAL</option><option>HIGH</option><option>MEDIUM</option><option>LOW</option>
          </select>
          <select className={controlClass} value={pattern} onChange={(event) => { setPattern(event.target.value); setOffset(0); }} aria-label="Filter by pattern">
            <option value="">All patterns</option><option value="peeling">Peeling</option><option value="coinjoin">CoinJoin-like</option><option value="fanin">Fan-in</option><option value="fanout">Fan-out</option><option value="multihop">Multi-hop</option><option value="burst">Burst</option>
          </select>
          <button className={buttonClass} onClick={() => void load()} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
        </div>
        {loading && !page ? <p className="mt-4 text-sm">Loading alert page…</p> : null}
        {page?.leads.length === 0 && <div className="mt-4"><EmptyState>No leads match these filters. No values are inferred or substituted.</EmptyState></div>}
        {page?.leads.length ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[700px] text-left text-sm">
              <thead><tr className="border-b text-xs uppercase text-slate-500"><th className="p-2">Rank</th><th className="p-2">Wallet</th><th className="p-2">Priority</th><th className="p-2">Confidence</th><th className="p-2">Tier</th><th className="p-2">Pattern</th><th className="p-2">Transactions</th><th className="p-2">Source</th></tr></thead>
              <tbody>{page.leads.map((alert) => <tr key={alert.alert_id} className={`cursor-pointer border-b hover:bg-slate-50 ${selected?.alert_id === alert.alert_id ? 'bg-orange-50' : ''}`} onClick={() => void selectAlert(alert)}>
                <td className="p-2">{alert.rank}</td><td className="max-w-[18rem] truncate p-2 font-mono">{alert.wallet_address}</td><td className="p-2">{alert.risk_score.toFixed(1)}</td><td className="p-2">{alert.confidence === null ? 'Unavailable' : `${(alert.confidence * 100).toFixed(0)}%`}</td><td className="p-2">{alert.risk_level}</td><td className="p-2">{alert.pattern_name || '—'}</td><td className="p-2">{formatCount(alert.transaction_count)}</td><td className="p-2">{alert.data_source || 'Unavailable'}</td>
              </tr>)}</tbody>
            </table>
          </div>
        ) : null}
        {page && <div className="mt-4 flex items-center justify-between text-sm"><span>{page.filtered_count} filtered / {page.total_leads} total · page source {page.data_source || 'unavailable'}</span><div className="flex gap-2"><button className={controlClass} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 25))}>Previous</button><button className={controlClass} disabled={offset + page.returned_count >= page.filtered_count} onClick={() => setOffset(offset + 25)}>Next</button></div></div>}
      </section>
      {selected && <div className="flex justify-end"><button className={controlClass} onClick={() => walletToInvestigate(selected.wallet_address)}>Open wallet investigation</button></div>}
      {selected && <AlertEvidence detail={detail} loading={detailLoading} error={detailError} onExpand={() => void expand()} expansion={expansion} expanding={expanding} expansionError={expansionError} />}
    </div>
  );
}

function InvestigationView({ initialWallet, source }: { initialWallet: string; source?: string | null }) {
  const [wallet, setWallet] = useState(initialWallet);
  const [dossier, setDossier] = useState<WalletInvestigationResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [expansion, setExpansion] = useState<SparseExpansionResponse | null>(null);
  const [expandError, setExpandError] = useState<string | null>(null);

  const investigate = useCallback(async (value: string) => {
    if (!value.trim()) return;
    setLoading(true);
    setError(null);
    setDossier(null);
    setExpansion(null);
    try {
      setDossier(await api.getWalletInvestigation(value.trim()));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Investigation request failed.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { if (initialWallet) void investigate(initialWallet); }, [initialWallet, investigate]);
  return (
    <div className="space-y-5">
      <header><h1 className="text-3xl font-black text-emerald-950">Wallet investigation</h1><p className="mt-2 text-sm text-slate-600">Observed transaction and network context only; correlation does not establish identity.</p><div className="mt-3"><SourceLabel source={source} /></div></header>
      <form className="flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); void investigate(wallet); }}>
        <input className={`${controlClass} min-w-[18rem] flex-1 font-mono`} value={wallet} onChange={(event) => setWallet(event.target.value)} placeholder="Wallet address" aria-label="Wallet address" />
        <button className={buttonClass} disabled={loading || !wallet.trim()}>{loading ? 'Loading…' : 'Investigate'}</button>
      </form>
      {error && <ErrorMessage message={error} />}
      {dossier && (
        <>
          <section className={panelClass}>
            <h2 className="break-all font-mono text-lg font-bold">{dossier.wallet.address}</h2>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <p>Transactions: <strong>{formatCount(dossier.wallet.transaction_count)}</strong></p>
              <p>Observed in: <strong>{formatCount(dossier.total_network_observations)} network observations</strong></p>
              <p>Input volume: <strong>{dossier.wallet.total_input_amount.toLocaleString()} BTC</strong></p>
              <p>Output volume: <strong>{dossier.wallet.total_output_amount.toLocaleString()} BTC</strong></p>
            </div>
            {dossier.risk && <p className="mt-3 text-sm">Priority {dossier.risk.score.toFixed(1)} / 100 · {dossier.risk.level} · anomaly percentile {dossier.risk.anomaly_percentile.toFixed(1)}</p>}
            <button className={`${buttonClass} mt-4`} onClick={async () => {
              setExpandError(null);
              try { setExpansion(await api.expandWallet(dossier.wallet.address)); }
              catch (reason) { setExpandError(reason instanceof Error ? reason.message : 'Expansion request failed.'); }
            }}>Bounded expansion / counterfactual</button>
          </section>
          {expandError && <ErrorMessage message={expandError} />}
          {expansion && <section className={panelClass}><h3 className="font-bold">Expansion evidence</h3><p className="mt-2 text-sm">Inspected {expansion.expansion_log.nodes_inspected} nodes; stop reason: {expansion.expansion_log.stop_reason}. Counterfactual priority delta: {expansion.counterfactual.all_top_k_delta.toFixed(2)}; fragile: {String(expansion.fragile)}.</p><p className="mt-2 text-sm">{expansion.dna.explanation}</p><ul className="mt-3 list-disc pl-5 text-sm">{expansion.next_best_actions.map((item) => <li key={item.evidence_item_id}>{item.action} — {item.justification}</li>)}</ul><p className="mt-2 text-xs font-bold text-orange-800">{expansion.how_to_read_this}</p></section>}
          <section className={panelClass}><h3 className="font-bold">Evidence</h3>{dossier.evidence.length ? <ul className="mt-3 space-y-2 text-sm">{dossier.evidence.map((item, index) => <li key={`${item.category}-${index}`} className="border-t pt-2"><strong>{item.category}</strong> · {item.message}</li>)}</ul> : <p className="mt-2 text-sm text-slate-500">No evidence items returned.</p>}</section>
          <section className={panelClass}><h3 className="font-bold">Observed transactions ({dossier.transactions.length} shown)</h3><div className="mt-3 max-h-80 overflow-auto"><table className="w-full text-left text-xs"><thead><tr><th className="p-2">Timestamp</th><th className="p-2">TXID</th><th className="p-2">Flow</th></tr></thead><tbody>{dossier.transactions.map((tx) => <tr className="border-t" key={tx.txid}><td className="p-2">{tx.timestamp}</td><td className="max-w-[20rem] truncate p-2 font-mono">{tx.txid}</td><td className="p-2">{tx.is_input ? 'Input' : 'Output'}</td></tr>)}</tbody></table></div></section>
        </>
      )}
      {!loading && !error && !dossier && <EmptyState>Enter a wallet address to load its observed dossier.</EmptyState>}
    </div>
  );
}

function GraphView({ initialWallet, source }: { initialWallet: string; source?: string | null }) {
  const graphRef = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);
  const [center, setCenter] = useState(initialWallet);
  const [hops, setHops] = useState(1);
  const [maxNodes, setMaxNodes] = useState(100);
  const [graph, setGraph] = useState<GraphSubgraphResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [edgeTypes, setEdgeTypes] = useState<string[]>([]);
  const [cutoff, setCutoff] = useState<number | null>(null);

  const loadGraph = useCallback(async (entity: string) => {
    if (!entity.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const next = await api.getEntitySubgraph(entity.startsWith('wallet:') ? entity : `wallet:${entity}`, hops, maxNodes);
      setGraph(next);
      setEdgeTypes(Array.from(new Set(next.links.map((link) => link.type))).sort());
      const times = next.links.map((link) => Date.parse(String(link.metadata?.timestamp ?? ''))).filter(Number.isFinite);
      setCutoff(times.length ? Math.max(...times) : null);
    } catch (reason) {
      setGraph(null);
      setError(reason instanceof Error ? reason.message : 'Unable to load graph neighborhood.');
    } finally {
      setLoading(false);
    }
  }, [hops, maxNodes]);
  useEffect(() => { if (initialWallet) { setCenter(initialWallet); void loadGraph(initialWallet); } }, [initialWallet, loadGraph]);

  const visibleLinks = useMemo(() => (graph?.links ?? []).filter((link) => {
    if (edgeTypes.length && !edgeTypes.includes(link.type)) return false;
    const raw = link.metadata?.timestamp;
    if (cutoff !== null && raw) {
      const time = Date.parse(String(raw));
      if (Number.isFinite(time) && time > cutoff) return false;
    }
    return true;
  }), [cutoff, edgeTypes, graph]);

  useEffect(() => {
    if (!graphRef.current || !graph) return;
    const nodeIds = new Set(graph.nodes.map((node) => node.id));
    const elements: cytoscape.ElementDefinition[] = [
      ...graph.nodes.map((node) => ({ data: { id: node.id, label: node.label || node.id, kind: node.type, risk: node.risk_level || '' } })),
      ...visibleLinks.flatMap((link: GraphLink, index) => {
        const source = typeof link.source === 'string' ? link.source : link.source.id;
        const target = typeof link.target === 'string' ? link.target : link.target.id;
        return nodeIds.has(source) && nodeIds.has(target)
          ? [{ data: { id: `${source}-${target}-${index}`, source, target, kind: link.type, evidence: String(link.metadata?.evidence_type ?? 'contextual') } }]
          : [];
      }),
    ];
    const cy = cytoscape({
      container: graphRef.current,
      elements,
      layout: { name: 'cose', animate: false, nodeRepulsion: 4000, idealEdgeLength: 80 },
      minZoom: 0.25,
      maxZoom: 3,
      style: [
        { selector: 'node', style: { 'background-color': '#0f766e', label: 'data(label)', color: '#0f172a', 'font-size': '9px', 'text-wrap': 'wrap', 'text-max-width': '100px', width: '18px', height: '18px' } },
        { selector: 'node[kind = "transaction"]', style: { 'background-color': '#f97316', shape: 'diamond' } },
        { selector: 'node[kind = "ip"], node[kind = "asn"], node[kind = "country"]', style: { 'background-color': '#2563eb', shape: 'round-rectangle' } },
        { selector: 'edge', style: { width: '1.5px', 'line-color': '#94a3b8', 'target-arrow-color': '#64748b', 'target-arrow-shape': 'triangle', 'curve-style': 'bezier', label: 'data(kind)', 'font-size': '7px' } },
        { selector: 'edge[evidence = "direct"]', style: { 'line-color': '#059669', 'target-arrow-color': '#059669' } },
        { selector: 'edge[evidence = "inferred"]', style: { 'line-color': '#ea580c', 'target-arrow-color': '#ea580c', 'line-style': 'dashed' } },
        { selector: 'edge[evidence = "contextual"]', style: { 'line-color': '#2563eb', 'target-arrow-color': '#2563eb', 'line-style': 'dotted' } },
      ],
    });
    cy.on('tap', 'node', (event) => {
      const node = event.target.data();
      if (node.kind === 'wallet') setCenter(String(node.id).replace(/^wallet:/, ''));
    });
    cyRef.current = cy;
    return () => { cy.destroy(); cyRef.current = null; };
  }, [graph, visibleLinks]);

  return (
    <div className="space-y-4">
      <header><h1 className="text-3xl font-black text-emerald-950">Bounded link analysis</h1><p className="mt-2 text-sm text-slate-600">The server caps each neighborhood at 500 nodes; the interface defaults to 100. Click a wallet node to use it as the next center.</p><div className="mt-3"><SourceLabel source={source} /></div></header>
      <section className={panelClass}>
        <form className="flex flex-wrap items-center gap-2" onSubmit={(event) => { event.preventDefault(); void loadGraph(center); }}>
          <input className={`${controlClass} min-w-[16rem] flex-1 font-mono`} value={center} onChange={(event) => setCenter(event.target.value)} aria-label="Graph center wallet" placeholder="Wallet address" />
          <label className="text-xs">Hops <select className={controlClass} value={hops} onChange={(event) => setHops(Number(event.target.value))}><option value={1}>1</option><option value={2}>2</option><option value={3}>3</option></select></label>
          <label className="text-xs">Node cap <select className={controlClass} value={maxNodes} onChange={(event) => setMaxNodes(Number(event.target.value))}><option value={50}>50</option><option value={100}>100</option><option value={150}>150</option><option value={500}>500</option></select></label>
          <button className={buttonClass} disabled={loading}>{loading ? 'Loading…' : 'Load graph'}</button>
        </form>
      </section>
      {error && <ErrorMessage message={error} retry={() => void loadGraph(center)} />}
      {graph && <>
        <section className={`${panelClass} flex flex-wrap items-center gap-4 text-sm`}>
          <span>{graph.meta.node_count} nodes · {visibleLinks.length} visible edges · truncated: {String(graph.meta.truncated)}</span>
          <div className="flex flex-wrap gap-3">{Array.from(new Set(graph.links.map((link) => link.type))).map((type) => <label key={type} className="flex items-center gap-1"><input type="checkbox" checked={edgeTypes.includes(type)} onChange={(event) => setEdgeTypes((current) => event.target.checked ? [...current, type] : current.filter((value) => value !== type))} />{type}</label>)}</div>
          {cutoff !== null && <label className="flex items-center gap-2">Time cutoff <input type="range" min={Math.min(...graph.links.map((link) => Date.parse(String(link.metadata?.timestamp ?? ''))).filter(Number.isFinite))} max={Math.max(...graph.links.map((link) => Date.parse(String(link.metadata?.timestamp ?? ''))).filter(Number.isFinite))} value={cutoff} onChange={(event) => setCutoff(Number(event.target.value))} /><span>{new Date(cutoff).toISOString()}</span></label>}
        </section>
        <div ref={graphRef} className="h-[560px] rounded-2xl border border-slate-200 bg-white" aria-label="Interactive Cytoscape transaction graph" />
      </>}
    </div>
  );
}

function ClustersView({ source }: { source?: string | null }) {
  const [data, setData] = useState<ClusterProfilesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.getClusterProfiles().then(setData).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Cluster data unavailable.')); }, []);
  return <div className="space-y-5"><header><h1 className="text-3xl font-black text-emerald-950">Inferred clusters</h1><p className="mt-2 text-sm text-slate-600">Cluster membership is an inferred grouping, not a claim of common ownership.</p><div className="mt-3"><SourceLabel source={source} /></div></header>{error && <ErrorMessage message={error} />}{!data && !error && <p>Loading cluster profiles…</p>}{data && <><p className="text-sm">{data.total_clusters} clusters · {data.total_wallets} wallets · {data.clustering_algorithm}</p><div className="grid gap-4 lg:grid-cols-2">{data.clusters.map((cluster) => <section key={cluster.cluster_id} className={panelClass}><h2 className="font-bold">{cluster.label}</h2><p className="mt-1 text-sm text-slate-600">{cluster.description}</p><p className="mt-3 text-sm">{cluster.wallet_count} wallets · mean risk {cluster.average_risk_score.toFixed(2)} · anomaly rate {cluster.anomaly_rate.toFixed(3)}</p><p className="mt-2 text-xs text-slate-500">Differentiating features: {cluster.top_differentiating_features.join(', ') || 'not returned'}</p></section>)}</div></>}</div>;
}

function PatternsView({ source }: { source?: string | null }) {
  const [data, setData] = useState<PatternPageResponse | null>(null);
  const [pattern, setPattern] = useState('');
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api.getPatternPage({ type: pattern || undefined, limit: 50, offset }).then(setData).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Pattern evidence unavailable.')), [offset, pattern]);
  useEffect(() => { void load(); }, [load]);
  return <div className="space-y-5"><header><h1 className="text-3xl font-black text-emerald-950">Pattern evidence</h1><p className="mt-2 text-sm text-slate-600">Structured detector output; classifications are investigative signals, not proof.</p><div className="mt-3"><SourceLabel source={source} /></div></header><div className="flex gap-2"><select className={controlClass} value={pattern} onChange={(event) => { setPattern(event.target.value); setOffset(0); }}><option value="">All patterns</option><option value="peeling">Peeling</option><option value="coinjoin">CoinJoin-like</option><option value="fanin">Fan-in</option><option value="fanout">Fan-out</option><option value="multihop">Multi-hop</option><option value="burst">Burst</option></select><button className={buttonClass} onClick={() => void load()}>Refresh</button></div>{error && <ErrorMessage message={error} retry={() => void load()} />}  {!data && !error && <p>Loading pattern evidence…</p>}{data?.items.length ? <><div className="space-y-3">{data.items.map((item) => <section className={panelClass} key={item.pattern_id}><div className="flex flex-wrap justify-between gap-2"><h2 className="font-bold">{item.pattern_type} · {item.pattern_id}</h2><span className="text-sm">Confidence {item.confidence == null ? 'Unavailable' : item.confidence.toFixed(2)} · {item.evidence_type}</span></div><p className="mt-2 text-xs text-slate-600">{item.member_txids.length} transaction IDs · {item.member_addresses.length} addresses · chain length {item.chain_length ?? 'n/a'}</p></section>)}</div><div className="flex justify-between"><button className={controlClass} disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous</button><button className={controlClass} disabled={!data || offset + data.items.length >= data.total} onClick={() => setOffset(offset + 50)}>Next</button></div></> : data && <EmptyState>No pattern evidence was returned for this filter.</EmptyState>}</div>;
}

function DatasetView({ onImported, source }: { onImported: () => void; source?: string | null }) {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<DatasetUploadResponse | null>(null);
  const [analysis, setAnalysis] = useState<Awaited<ReturnType<typeof api.getAnalysisStatus>> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.getAnalysisStatus()
      .then(setAnalysis)
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Unable to load analysis status.'));
  }, []);
  async function upload() {
    if (!file) return;
    setBusy(true); setError(null); setResult(null);
    try { setResult(await api.uploadDataset(file)); setAnalysis(await api.getAnalysisStatus()); onImported(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Dataset upload failed.'); }
    finally { setBusy(false); }
  }
  async function runAnalysis() {
    setBusy(true); setError(null);
    try {
      await api.runAnalysis();
      setAnalysis(await api.getAnalysisStatus());
      onImported();
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Analysis run failed.'); }
    finally { setBusy(false); }
  }
  async function loadBenchmark() {
    setBusy(true); setError(null); setResult(null);
    try { setResult(await api.loadBenchmarkDataset()); setAnalysis(await api.getAnalysisStatus()); onImported(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Synthetic benchmark load failed.'); }
    finally { setBusy(false); }
  }
  return (
    <div className="space-y-5">
      <header><h1 className="text-3xl font-black text-emerald-950">Dataset import</h1><p className="mt-2 text-sm text-slate-600">CSV, JSON, and XML uploads are sent to the local API. The server validates, hashes, and quarantines rejected records.</p></header>
      {error && <ErrorMessage message={error} />}
      <section className={panelClass}>
        <label className="block text-sm font-bold">Dataset file<input className="mt-2 block w-full text-sm" type="file" accept=".csv,.json,.xml,text/csv,application/json,application/xml,text/xml" onChange={(event) => setFile(event.target.files?.[0] ?? null)} /></label>
        <div className="mt-4 flex flex-wrap gap-2"><button className={buttonClass} disabled={!file || busy} onClick={() => void upload()}><Upload className="mr-2 inline h-4 w-4" />{busy ? 'Importing…' : 'Upload dataset'}</button><button className={controlClass} disabled={busy} onClick={() => void loadBenchmark()}>Load actual synthetic benchmark dataset</button><button className={controlClass} disabled={busy} onClick={() => void runAnalysis()}>{busy ? 'Working…' : 'Run analysis on active dataset'}</button></div>
        <p className="mt-3 text-xs text-slate-600">Analysis status: {analysis?.has_analysis ? `computed${analysis.analyzed_at ? ` at ${analysis.analyzed_at}` : ''}` : 'not evaluated'} · data source: {source || 'unavailable'}</p>
      </section>
      {result && <section className={panelClass}>
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-bold">Import result: {result.validation_status} · {result.pipeline_status}</h2><SourceLabel source={result.data_source} /></div>
        <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4"><div><dt className="text-slate-500">Rows read</dt><dd>{formatCount(result.total_rows)}</dd></div><div><dt className="text-slate-500">Valid rows</dt><dd>{formatCount(result.valid_rows)}</dd></div><div><dt className="text-slate-500">Rejected rows</dt><dd>{formatCount(result.rejected_rows)}</dd></div><div><dt className="text-slate-500">SHA-256</dt><dd className="break-all font-mono text-xs">{result.source_sha256 || 'Unavailable'}</dd></div></dl>
        <details className="mt-4"><summary className="cursor-pointer font-bold">Quarantine preview ({result.rejected_details?.length ?? 0})</summary>{result.rejected_details?.length ? <pre className="mt-2 max-h-80 overflow-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify(result.rejected_details, null, 2)}</pre> : <p className="mt-2 text-sm text-slate-600">No rejected records were returned.</p>}</details>
        <details className="mt-3"><summary className="cursor-pointer font-bold">Measured stage timings</summary><pre className="mt-2 rounded bg-slate-50 p-3 text-xs">{JSON.stringify(result.stage_timings_ms, null, 2)}</pre></details>
      </section>}
    </div>
  );
}

function ModelsView() {
  const [metrics, setMetrics] = useState<ModelMetricsResponse | null>(null);
  const [real, setReal] = useState<RealDataResultsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { Promise.all([api.getModelMetrics(), api.getRealDataResults()]).then(([synthetic, publicResults]) => { setMetrics(synthetic); setReal(publicResults); }).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Model reports unavailable.')); }, []);
  return <div className="space-y-5">
    <header><h1 className="text-3xl font-black text-emerald-950">Model reports</h1><p className="mt-2 text-sm text-slate-600">Benchmark results are distinct from wallet alert scoring. Missing reports stay explicitly unevaluated.</p></header>
    {error && <ErrorMessage message={error} />}
    <section className={panelClass}><div className="flex flex-wrap justify-between gap-2"><h2 className="font-bold">Synthetic evaluation</h2><SourceLabel source={metrics?.data_source || 'synthetic'} /></div>{!metrics ? <p className="mt-3 text-sm">Loading report…</p> : metrics.status === 'not_evaluated' ? <EmptyState>status: not_evaluated. Run the evaluation task to create a report.</EmptyState> : <pre className="mt-3 max-h-[34rem] overflow-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify(metrics, null, 2)}</pre>}</section>
    <section className={panelClass}><div className="flex flex-wrap justify-between gap-2"><h2 className="font-bold">Public real-data benchmarks</h2><SourceLabel source={real?.data_source || 'real_public'} /></div>{!real ? <p className="mt-3 text-sm">Loading public-data reports…</p> : real.status === 'not_evaluated' ? <EmptyState>status: not_evaluated. No real-public evaluation report is available.</EmptyState> : <div className="mt-3 grid gap-4 lg:grid-cols-2">{Object.entries(real.datasets ?? {}).map(([name, report]) => <section className="rounded-xl border border-slate-200 p-4" key={name}><h3 className="font-bold">{name}</h3><SourceLabel source={String(report.data_source || 'real_public')} /><pre className="mt-3 max-h-96 overflow-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify(report, null, 2)}</pre></section>)}</div>}</section>
  </div>;
}

function CasesView({ writable }: { writable: boolean }) {
  const [casePage, setCasePage] = useState<CasePage | null>(null);
  const [selected, setSelected] = useState<CaseDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [newCaseTitle, setNewCaseTitle] = useState('');
  const [newCaseDescription, setNewCaseDescription] = useState('');
  const [alertId, setAlertId] = useState('');
  const [note, setNote] = useState('');
  const [newLeadId, setNewLeadId] = useState('');
  const [decision, setDecision] = useState<CaseDecision['decision']>('annotate');
  const [decisionBody, setDecisionBody] = useState('');
  const [downloadUrl, setDownloadUrl] = useState<string | null>(null);
  const [downloadHash, setDownloadHash] = useState<string | null>(null);

  const refreshCases = useCallback(async () => {
    try {
      setCasePage(await api.listCases());
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Cases are unavailable.');
    }
  }, []);

  useEffect(() => { void refreshCases(); }, [refreshCases]);
  useEffect(() => () => {
    if (downloadUrl) URL.revokeObjectURL(downloadUrl);
  }, [downloadUrl]);

  async function loadCase(caseId: string) {
    const result = await api.getCase(caseId);
    setSelected(result);
    setTitle(result.title);
    setDescription(result.description);
    setError(null);
    return result;
  }

  async function createCase(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      const created = await api.createCase({
        title: newCaseTitle,
        description: newCaseDescription,
        alert_id: alertId,
      });
      setSelected(created);
      setTitle(created.title);
      setDescription(created.description);
      setNewCaseTitle('');
      setNewCaseDescription('');
      setAlertId('');
      await refreshCases();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to create case.');
    } finally {
      setBusy(false);
    }
  }

  async function updateCase(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    setBusy(true);
    try {
      setSelected(await api.updateCase(selected.case_id, { title, description }));
      await refreshCases();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to update case.');
    } finally {
      setBusy(false);
    }
  }

  async function deleteCase() {
    if (!selected) return;
    if (!window.confirm('Archive this case? Its audit trail and snapshots will be retained.')) return;
    setBusy(true);
    try {
      await api.deleteCase(selected.case_id);
      setSelected(null);
      await refreshCases();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to delete case.');
    } finally {
      setBusy(false);
    }
  }

  async function pinLead(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    setBusy(true);
    try {
      await api.pinCaseLead(selected.case_id, newLeadId);
      await loadCase(selected.case_id);
      setNewLeadId('');
      await refreshCases();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to pin lead.');
    } finally {
      setBusy(false);
    }
  }

  async function addNote(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    setBusy(true);
    try {
      await api.addCaseNote(selected.case_id, note);
      await loadCase(selected.case_id);
      setNote('');
      await refreshCases();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to add note.');
    } finally {
      setBusy(false);
    }
  }

  async function addDecision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    setBusy(true);
    try {
      await api.addCaseDecision(
        selected.case_id,
        decision,
        selected.leads[0]?.lead_id,
        decisionBody,
      );
      await loadCase(selected.case_id);
      setDecisionBody('');
      await refreshCases();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to record decision.');
    } finally {
      setBusy(false);
    }
  }

  async function exportCase() {
    if (!selected) return;
    setBusy(true);
    try {
      const result = await api.exportCase(selected.case_id);
      setDownloadUrl(URL.createObjectURL(result.blob));
      setDownloadHash(result.sha256);
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to export case.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-3xl font-black text-emerald-950">Investigative cases</h1>
        <p className="mt-2 text-sm text-slate-600">Pinned leads retain immutable source provenance. Notes and decisions do not train or alter models.</p>
        {selected && <div className="mt-3"><SourceLabel source={selected.snapshot.data_source} /></div>}
      </header>
      {error && <ErrorMessage message={error} />}
      <div className="grid gap-5 xl:grid-cols-[minmax(16rem,0.8fr)_minmax(0,1.5fr)]">
        <section className={`${panelClass} space-y-4`}>
          {writable && (
            <form className="space-y-3 border-b border-slate-200 pb-4" onSubmit={(event) => void createCase(event)}>
              <h2 className="font-bold">Create from a current lead</h2>
              <input className={`${controlClass} w-full`} required maxLength={160} placeholder="Case title" value={newCaseTitle} onChange={(event) => setNewCaseTitle(event.target.value)} />
              <textarea className={`${controlClass} w-full`} maxLength={4000} placeholder="Description" value={newCaseDescription} onChange={(event) => setNewCaseDescription(event.target.value)} />
              <input className={`${controlClass} w-full`} required maxLength={128} placeholder="Alert ID or wallet address" value={alertId} onChange={(event) => setAlertId(event.target.value)} />
              <button className={buttonClass} disabled={busy}>{busy ? 'Working…' : 'Create case'}</button>
            </form>
          )}
          <div className="flex items-center justify-between gap-2"><h2 className="font-bold">Cases ({casePage?.total ?? '…'})</h2><button className={controlClass} onClick={() => void refreshCases()}>Refresh</button></div>
          {casePage?.cases.length ? casePage.cases.map((item) => (
            <button key={item.case_id} className={`block w-full rounded-xl border p-3 text-left ${selected?.case_id === item.case_id ? 'border-emerald-800 bg-emerald-50' : 'border-slate-200'}`} onClick={() => void loadCase(item.case_id).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Case details unavailable.'))}>
              <span className="block font-bold">{item.title}</span>
              <span className="mt-1 block text-xs text-slate-600">{item.lead_count} lead(s) · {item.note_count} note(s) · {item.snapshot.data_source}</span>
            </button>
          )) : casePage && <EmptyState>No cases are assigned to this account.</EmptyState>}
        </section>
        <section className={panelClass}>
          {!selected ? <EmptyState>Select a case to review its immutable evidence and annotations.</EmptyState> : (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div><h2 className="break-all text-xl font-black">{selected.title}</h2><p className="mt-1 text-xs text-slate-500">Case {selected.case_id} · snapshot {selected.snapshot_sha256}</p></div>
                <button className={controlClass} disabled={busy || !writable} onClick={() => void exportCase()}>Export hashed PDF</button>
              </div>
              {downloadUrl && <p className="text-sm"><a className="font-bold text-emerald-800 underline" href={downloadUrl} download={`case-${selected.case_id}.pdf`}>Download PDF</a>{downloadHash && <span className="ml-2 break-all font-mono text-xs">SHA-256 {downloadHash}</span>}</p>}
              <dl className="grid gap-2 rounded-xl bg-slate-50 p-3 text-xs sm:grid-cols-2"><div><dt className="text-slate-500">Dataset SHA-256</dt><dd className="break-all font-mono">{selected.snapshot.dataset_sha256}</dd></div><div><dt className="text-slate-500">Run</dt><dd>{selected.snapshot.run_id} · {selected.snapshot.run_at}</dd></div><div><dt className="text-slate-500">Model / parser</dt><dd>{selected.snapshot.model_version} / {selected.snapshot.parser_version}</dd></div><div><dt className="text-slate-500">Rules</dt><dd>{selected.snapshot.rule_versions.join(', ')}</dd></div></dl>
              {writable && <form className="space-y-2 border-b border-slate-200 pb-4" onSubmit={(event) => void updateCase(event)}><h3 className="font-bold">Case details</h3><input className={`${controlClass} w-full`} required maxLength={160} value={title} onChange={(event) => setTitle(event.target.value)} /><textarea className={`${controlClass} w-full`} maxLength={4000} value={description} onChange={(event) => setDescription(event.target.value)} /><div className="flex gap-2"><button className={buttonClass} disabled={busy}>Save changes</button><button type="button" className={controlClass} disabled={busy} onClick={() => void deleteCase()}>Archive case</button></div></form>}
              <div><h3 className="font-bold">Pinned leads</h3><ul className="mt-2 space-y-2 text-sm">{selected.leads.map((lead) => <li className="rounded-lg border border-slate-200 p-3" key={lead.lead_id}><span className="break-all font-mono">{lead.wallet_address}</span><span className="ml-2">Priority {lead.detail.risk_score.toFixed(1)} · {lead.detail.risk_level}</span><p className="mt-1 break-all text-xs text-slate-500">Alert {lead.alert_id} · SHA-256 {lead.snapshot_sha256}</p></li>)}</ul>{writable && <form className="mt-3 flex flex-wrap gap-2" onSubmit={(event) => void pinLead(event)}><input className={`${controlClass} min-w-0 flex-1`} required maxLength={128} placeholder="Alert ID or wallet address" value={newLeadId} onChange={(event) => setNewLeadId(event.target.value)} /><button className={buttonClass} disabled={busy}>Pin lead</button></form>}</div>
              <div className="grid gap-4 lg:grid-cols-2">
                <div><h3 className="font-bold">Notes</h3><ul className="mt-2 space-y-2 text-sm">{selected.notes.map((item) => <li key={item.note_id} className="rounded-lg bg-slate-50 p-3"><p className="whitespace-pre-wrap">{item.body}</p><p className="mt-1 text-xs text-slate-500">{item.author_id} · {item.created_at}</p></li>)}</ul>{writable && <form className="mt-3 space-y-2" onSubmit={(event) => void addNote(event)}><textarea className={`${controlClass} w-full`} required maxLength={4000} value={note} onChange={(event) => setNote(event.target.value)} placeholder="Append a note" /><button className={buttonClass} disabled={busy}>Add note</button></form>}</div>
                <div><h3 className="font-bold">Decisions</h3><ul className="mt-2 space-y-2 text-sm">{selected.decisions.map((item) => <li key={item.decision_id} className="rounded-lg bg-slate-50 p-3"><strong>{item.decision}</strong>{item.body && <p className="mt-1 whitespace-pre-wrap">{item.body}</p>}<p className="mt-1 text-xs text-slate-500">{item.actor_id} · {item.created_at}</p></li>)}</ul>{writable && <form className="mt-3 space-y-2" onSubmit={(event) => void addDecision(event)}><select className={controlClass} value={decision} onChange={(event) => setDecision(event.target.value as CaseDecision['decision'])}><option value="annotate">Annotate</option><option value="confirm">Confirm</option><option value="reject">Reject</option></select><textarea className={`${controlClass} w-full`} maxLength={2000} value={decisionBody} onChange={(event) => setDecisionBody(event.target.value)} placeholder="Decision note" /><button className={buttonClass} disabled={busy}>Record decision</button><p className="text-xs text-slate-500">For later evaluation only; it does not change model outputs.</p></form>}</div>
              </div>
              <p className="text-xs text-orange-800">Investigative lead — not proof. Correlation does not establish identity or guilt.</p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export default function LiveDashboard() {
  const { user, logout } = useAuth();
  const [searchParams] = useSearchParams();
  const initialWallet = searchParams.get('account') || '';
  const [view, setView] = useState<View>(initialWallet ? 'investigation' : 'overview');
  const [investigationWallet, setInvestigationWallet] = useState(initialWallet);
  const [stats, setStats] = useState<DatasetStatsResponse | null>(null);
  const [active, setActive] = useState<ActiveDatasetStatus | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisStatusResponse | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const source = stats?.data_source ?? active?.data_source;

  const refreshOverview = useCallback(async () => {
    setOverviewError(null);
    const [statsResult, activeResult, analysisResult] = await Promise.allSettled([
      api.getDatasetStats(),
      api.getActiveDataset(),
      api.getAnalysisStatus(),
    ]);
    if (statsResult.status === 'fulfilled') setStats(statsResult.value);
    if (activeResult.status === 'fulfilled') setActive(activeResult.value);
    if (analysisResult.status === 'fulfilled') setAnalysis(analysisResult.value);
    const failures = [statsResult, activeResult, analysisResult].filter((result) => result.status === 'rejected');
    if (failures.length) {
      const first = failures[0] as PromiseRejectedResult;
      setOverviewError(first.reason instanceof Error ? first.reason.message : 'Unable to load dataset status.');
    }
  }, []);
  useEffect(() => { void refreshOverview(); }, [refreshOverview]);

  function navigateToInvestigation(wallet: string) {
    setInvestigationWallet(wallet);
    setView('investigation');
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <aside className="border-b border-emerald-950 bg-emerald-950 px-4 py-3 text-white">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3">
          <div><p className="text-xs font-bold uppercase tracking-[0.2em] text-emerald-300">NIRIKSHAK · Live workspace</p><p className="text-sm">Signed in as {user?.username || 'analyst'}{user ? ` · ${user.role}` : ''}</p></div>
          <button className="rounded-lg border border-white/30 px-3 py-2 text-sm font-bold hover:bg-white/10" onClick={logout}><LogOut className="mr-2 inline h-4 w-4" />Sign out</button>
        </div>
      </aside>
      <div className="mx-auto grid max-w-[1600px] gap-5 p-4 lg:grid-cols-[230px_minmax(0,1fr)] lg:p-6">
        <nav className="h-fit rounded-2xl border border-slate-200 bg-white p-2 shadow-sm" aria-label="Investigation views">
          {navigation.map(({ id, label, icon: Icon }) => <button key={id} onClick={() => setView(id)} className={`mb-1 flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left text-sm font-bold ${view === id ? 'bg-emerald-950 text-white' : 'text-slate-700 hover:bg-slate-100'}`}><Icon className="h-4 w-4" />{label}</button>)}
          <button onClick={() => void refreshOverview()} className="mt-2 flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left text-sm font-bold text-slate-700 hover:bg-slate-100"><RefreshCw className="h-4 w-4" />Refresh status</button>
        </nav>
        <main className="min-w-0">
          {view === 'overview' && <Overview source={source} stats={stats} active={active} analysis={analysis} error={overviewError} refresh={() => void refreshOverview()} />}
          {view === 'alerts' && <AlertsView source={source} walletToInvestigate={navigateToInvestigation} />}
          {view === 'investigation' && <InvestigationView key={investigationWallet} initialWallet={investigationWallet} source={source} />}
          {view === 'graph' && <GraphView initialWallet={initialWallet} source={source} />}
          {view === 'clusters' && <ClustersView source={source} />}
          {view === 'patterns' && <PatternsView source={source} />}
          {view === 'datasets' && <DatasetView source={source} onImported={() => void refreshOverview()} />}
          {view === 'models' && <ModelsView />}
          {view === 'cases' && <CasesView writable={user?.role === 'analyst' || user?.role === 'admin'} />}
          <p className="mt-8 flex items-center gap-2 text-xs text-slate-500"><Shield className="h-4 w-4" />All flagged items are investigative leads, not proof. Network correlation does not identify a wallet owner.</p>
        </main>
      </div>
    </div>
  );
}
