import { clearAccessToken, getAccessToken } from './auth';

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? 'http://localhost:8000' : window.location.origin);

function getAuthHeaders(): Record<string, string> {
  const token = getAccessToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function responseError(response: Response): Promise<Error> {
  const text = await response.text();
  let message = `Request failed (${response.status})`;
  try {
    const body: unknown = JSON.parse(text);
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      const detail = (body as { detail?: unknown }).detail;
      if (typeof detail === 'string') message = detail;
    }
  } catch {
    if (text) message = text;
  }
  return Object.assign(new Error(message), { status: response.status });
}

function handleUnauthorized(response: Response, requestPath: string): void {
  if (response.status === 401 && requestPath !== '/api/auth/login' && getAccessToken()) {
    clearAccessToken();
    window.dispatchEvent(new Event('nirikshak:unauthorized'));
  }
}

async function apiGet<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: getAuthHeaders(),
  });

  if (!response.ok) {
    handleUnauthorized(response, path);
    throw await responseError(response);
  }

  return response.json() as Promise<T>;
}

async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeaders(),
    },
    body: body ? JSON.stringify(body) : undefined,
  });

  if (!response.ok) {
    handleUnauthorized(response, path);
    throw await responseError(response);
  }

  return response.json() as Promise<T>;
}

async function apiDownload(path: string): Promise<{
  blob: Blob;
  sha256: string | null;
  snapshotSha256: string | null;
}> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: getAuthHeaders(),
  });

  if (!response.ok) {
    handleUnauthorized(response, path);
    throw await responseError(response);
  }

  return {
    blob: await response.blob(),
    sha256: response.headers.get('X-Content-SHA256'),
    snapshotSha256: response.headers.get('X-Case-Snapshot-SHA256'),
  };
}

async function apiUpload<T>(path: string, file: File): Promise<T> {
  const formData = new FormData();
  formData.append('file', file);

  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: getAuthHeaders(),
    body: formData,
  });

  if (!response.ok) {
    handleUnauthorized(response, path);
    throw await responseError(response);
  }

  return response.json() as Promise<T>;
}

export const api = {
  login: (username: string, password: string) =>
    apiPost<LoginResponse>('/api/auth/login', { username, password }),
  getCurrentUser: () => apiGet<AuthUser>('/api/auth/me'),
  getTransactions: () => apiGet<Array<{ account_id?: string; timestamp?: string; transaction_id?: string }>>('/api/transactions'),
  getModelMetrics: () => apiGet<ModelMetricsResponse>('/api/model/metrics'),
  getModelFeatures: () => apiGet<{ features?: ModelFeatureImportance[] }>('/api/model/features'),
  getAlerts: async (filters?: { severity?: string; status?: string; classification?: string; account_id?: string; limit?: number; min_risk_score?: number; risk_level?: string }) => {
    const params = new URLSearchParams();
    Object.entries(filters ?? {}).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') params.set(key, String(value));
    });
    const query = params.toString();
    const result = await apiGet<AlertRecord[] | { total_alerts?: number; alerts?: AlertRecord[]; total_leads?: number; leads?: AlertRecord[] }>(`/api/alerts${query ? `?${query}` : ''}`);
    if (Array.isArray(result)) return result;
    if (result && Array.isArray(result.alerts)) return result.alerts;
    if (result && Array.isArray((result as { leads?: AlertRecord[] }).leads)) return (result as { leads?: AlertRecord[] }).leads!;
    throw new Error('Unexpected alert list response shape');
  },
  listAlerts: (filters: AlertListFilters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') params.set(key, String(value));
    });
    const query = params.toString();
    return apiGet<AlertsPageResponse>(`/api/alerts${query ? `?${query}` : ''}`);
  },
  getAlertChanges: (alertId: string) =>
    apiGet<AlertChangeResponse>(`/api/alerts/${encodeURIComponent(alertId)}/changes`),
  
  // Phase 5/6 Bitcoin Graph API
  getGraphStats: () => apiGet<GraphStatsResponse>('/api/graph/stats'),
  searchGraph: (query: string, limit: number = 20) => 
    apiGet<GraphSearchResponse>(`/api/graph/search?q=${encodeURIComponent(query)}&limit=${limit}`),
  getEntityDetails: (entityId: string) => 
    apiGet<GraphEntityDetails>(`/api/graph/${encodeURIComponent(entityId)}`),
  getEntitySubgraph: (
    entityId: string, 
    hops: number = 1, 
    maxNodes: number = 100, 
    minRiskScore?: number, 
    riskLevel?: string
  ) => {
    const params = new URLSearchParams({
      hops: String(hops),
      max_nodes: String(maxNodes),
    });
    if (minRiskScore !== undefined && minRiskScore !== null) {
      params.set('min_risk_score', String(minRiskScore));
    }
    if (riskLevel) {
      params.set('risk_level', riskLevel);
    }
    return apiGet<GraphSubgraphResponse>(`/api/graph/${encodeURIComponent(entityId)}/subgraph?${params.toString()}`);
  },
  getGraphPath: (source: string, target: string, maxHops: number = 10) =>
    apiGet<GraphPathResponse>(`/api/graph/path?source=${encodeURIComponent(source)}&target=${encodeURIComponent(target)}&max_hops=${maxHops}`),
  getAlertDetails: (alertId: string) =>
    apiGet<AlertDetailResponse>(`/api/alerts/${encodeURIComponent(alertId)}`),
  getWalletInvestigation: (walletId: string, txLimit: number = 50, netLimit: number = 50) =>
    apiGet<WalletInvestigationResponse>(`/api/investigations/${encodeURIComponent(walletId)}?tx_limit=${txLimit}&net_limit=${netLimit}`),
  expandWallet: (walletId: string, options: SparseExpandRequest = {}) =>
    apiPost<SparseExpansionResponse>(`/api/investigations/${encodeURIComponent(walletId)}/expand`, options),



  // Dataset Lifecycle & Pipeline API (Hackathon Demo Mode)
  uploadDataset: (file: File) =>
    apiUpload<DatasetUploadResponse>('/api/datasets/upload', file),
  loadBenchmarkDataset: () =>
    apiPost<DatasetUploadResponse>('/api/datasets/load-benchmark', {}),
  getActiveDataset: () =>
    apiGet<ActiveDatasetStatus>('/api/datasets/active'),
  getDatasetStats: () =>
    apiGet<DatasetStatsResponse>('/api/stats'),
  getAnalysisStatus: () =>
    apiGet<AnalysisStatusResponse>('/api/analysis/status'),
  runAnalysis: () =>
    apiPost<AnalysisStatusResponse>('/api/analysis/run', {}),
  getPatternPage: (filters: { type?: string; limit?: number; offset?: number } = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== undefined && value !== '') params.set(key, String(value));
    });
    const query = params.toString();
    return apiGet<PatternPageResponse>(`/api/patterns${query ? `?${query}` : ''}`);
  },
  getClusterProfiles: () => apiGet<ClusterProfilesResponse>('/api/clusters'),
  getClusterPage: (clusterId: number, limit = 50, offset = 0) =>
    apiGet<ClusterDetailResponse>(`/api/clusters/${clusterId}?limit=${limit}&offset=${offset}`),
  getEntityPage: (limit = 50, offset = 0) =>
    apiGet<EntityPageResponse>(`/api/clusters/entities?limit=${limit}&offset=${offset}`),
  getRealDataResults: () => apiGet<RealDataResultsResponse>('/api/model/real-data'),
  listCases: (limit = 50, offset = 0) =>
    apiGet<CasePage>(`/api/cases?limit=${limit}&offset=${offset}`),
  getCase: (caseId: string) =>
    apiGet<CaseDetail>(`/api/cases/${encodeURIComponent(caseId)}`),
  createCase: (payload: {
    title: string;
    description?: string;
    alert_id: string;
    assigned_user_ids?: string[];
  }) => apiPost<CaseDetail>('/api/cases', payload),
  updateCase: (caseId: string, payload: { title?: string; description?: string }) =>
    fetch(`${API_BASE_URL}/api/cases/${encodeURIComponent(caseId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
      body: JSON.stringify(payload),
    }).then(async (response) => {
      if (!response.ok) {
        handleUnauthorized(response, `/api/cases/${caseId}`);
        throw await responseError(response);
      }
      return response.json() as Promise<CaseDetail>;
    }),
  deleteCase: async (caseId: string) => {
    const path = `/api/cases/${encodeURIComponent(caseId)}`;
    const response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'DELETE',
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      handleUnauthorized(response, path);
      throw await responseError(response);
    }
  },
  pinCaseLead: (caseId: string, alertId: string) =>
    apiPost<CaseLeadSnapshot>(
      `/api/cases/${encodeURIComponent(caseId)}/leads`,
      { alert_id: alertId },
    ),
  addCaseNote: (caseId: string, body: string) =>
    apiPost<CaseNote>(`/api/cases/${encodeURIComponent(caseId)}/notes`, { body }),
  addCaseDecision: (
    caseId: string,
    decision: CaseDecision['decision'],
    leadId?: string,
    body = '',
  ) => apiPost<CaseDecision>(`/api/cases/${encodeURIComponent(caseId)}/decisions`, {
    decision, lead_id: leadId || null, body,
  }),
  exportCase: (caseId: string) =>
    apiDownload(`/api/cases/${encodeURIComponent(caseId)}/export`),
};

export interface LoginResponse {
  access_token: string;
  token_type: 'bearer';
  expires_in: number;
}

export interface AuthUser {
  user_id: string;
  username: string;
  role: 'admin' | 'analyst' | 'viewer';
  enabled: boolean;
}

export interface AlertListFilters {
  limit?: number;
  offset?: number;
  min_risk_score?: number;
  risk_level?: string;
  pattern?: string;
}

export interface AlertSummary {
  alert_id: string;
  rank: number;
  wallet_address: string;
  risk_score: number;
  confidence: number | null;
  risk_level: string;
  anomaly_score: number;
  anomaly_percentile: number;
  transaction_count: number;
  total_volume: number;
  unique_ip_count: number;
  unique_country_count: number;
  primary_reason: string;
  pattern_name?: string | null;
  data_source: string | null;
}

export interface AlertsPageResponse {
  total_leads: number;
  filtered_count: number;
  returned_count: number;
  limit: number;
  offset: number;
  data_source?: string | null;
  leads: AlertSummary[];
}

export interface PatternItem {
  pattern_id: string;
  pattern_type: string;
  member_txids: string[];
  member_addresses: string[];
  parameters: Record<string, number>;
  confidence?: number | null;
  evidence_type: string;
  chain_length: number | null;
  total_peeled: number | null;
}

export interface PatternPageResponse {
  total: number;
  limit: number;
  offset: number;
  items: PatternItem[];
}

export interface EntityProfile {
  entity_cluster_id: string;
  cluster_size: number;
  cluster_volume: number;
  first_seen: string;
  last_seen: string;
  dominant_asn: string | null;
  dominant_country: string | null;
  time_span_seconds: number;
  mean_anomaly_score: number | null;
}

export interface EntityPageResponse {
  total: number;
  limit: number;
  offset: number;
  items: EntityProfile[];
}

export interface RealDataResultsResponse {
  status: 'evaluated' | 'partial' | 'not_evaluated';
  data_source?: 'real_public';
  datasets?: Record<string, Record<string, unknown>>;
}

export interface CaseSnapshot {
  dataset_sha256: string;
  parser_version: string;
  model_version: string;
  model_file_sha256?: string | null;
  rule_versions: string[];
  run_id: string;
  run_at: string;
  data_source: string;
}

export interface CaseLeadSnapshot {
  lead_id: string;
  alert_id: string;
  wallet_address: string;
  snapshot_sha256: string;
  detail: AlertDetailResponse;
  added_by: string;
  created_at: string;
}

export interface CaseNote {
  note_id: string;
  author_id: string;
  body: string;
  created_at: string;
}

export interface CaseDecision {
  decision_id: string;
  lead_id: string | null;
  actor_id: string;
  decision: 'confirm' | 'reject' | 'annotate';
  body: string;
  created_at: string;
}

export interface CaseSummary {
  case_id: string;
  title: string;
  description: string;
  owner_id: string;
  assigned_user_ids: string[];
  snapshot: CaseSnapshot;
  snapshot_sha256: string;
  created_at: string;
  updated_at: string;
  lead_count: number;
  note_count: number;
  decision_count: number;
}

export interface CaseDetail extends CaseSummary {
  leads: CaseLeadSnapshot[];
  notes: CaseNote[];
  decisions: CaseDecision[];
}

export interface CasePage {
  total: number;
  cases: CaseSummary[];
}

export interface StorageInfo {
  normalized: boolean;
  storage_dir: string;
  transactions_file: string;
  wallets_file: string;
  network_observations_file: string;
  table_counts: Record<string, number>;
}

export interface DatasetUploadResponse {
  filename: string;
  source_sha256?: string | null;
  data_source?: string | null;
  detected_format: string;
  total_rows: number;
  valid_rows: number;
  rejected_rows: number;
  validation_status: string;
  rejected_details?: Array<Record<string, unknown>>;
  pipeline_status: string;
  stage_timings_ms: Record<string, number>;
  summary?: {
    total_transactions: number;
    unique_wallets: number;
    unique_ips: number;
    total_btc_volume: number;
    time_range_start: string;
    time_range_end: string;
  } | null;
  analysis_summary?: {
    wallets_analyzed: number;
    anomalies_detected: number;
    critical_risk_leads: number;
    high_risk_leads: number;
    cluster_count: number;
    duration_seconds: number;
  } | null;
  graph_summary?: {
    total_nodes: number;
    total_edges: number;
    wallet_nodes: number;
    transaction_nodes: number;
  } | null;
  storage?: StorageInfo | null;
}

export interface ActiveDatasetStatus {
  has_dataset: boolean;
  filename?: string | null;
  data_source?: string | null;
  detected_format?: string | null;
  total_transactions: number;
  total_wallets: number;
  anomalies_detected: number;
  high_risk_leads: number;
  critical_risk_leads: number;
  cluster_count: number;
  graph_nodes: number;
  graph_edges: number;
  stage_timings_ms: Record<string, number>;
  analyzed_at?: string | null;
}

export interface DatasetStatsResponse {
  status: string;
  data_source?: string | null;
  message?: string | null;
  transactions: number;
  wallets: number;
  network_observations: number;
  unique_ips: number;
  total_btc: number;
  time_range: { start: string | null; end: string | null };
  geoip_sources: Record<string, number>;
}

export interface AnalysisStatusResponse {
  status?: string;
  has_analysis: boolean;
  analyzed_at?: string | null;
  wallets_analyzed?: number;
  anomalies_detected?: number;
  critical_risk_leads?: number;
  high_risk_leads?: number;
  medium_risk_leads?: number;
  low_risk_leads?: number;
  model_type?: string;
  cluster_count?: number;
  analysis_duration_seconds?: number;
  output_files?: Record<string, string>;
}

export interface WalletSummary {
  address: string;
  first_seen?: string | null;
  last_seen?: string | null;
  transaction_count: number;
  input_transaction_count: number;
  output_transaction_count: number;
  total_input_amount: number;
  total_output_amount: number;
}

export interface RiskDossier {
  score: number;
  level: string;
  anomaly_score: number;
  anomaly_percentile: number;
  is_outlier?: boolean;
  subscores: {
    anomaly?: number;
    activity?: number;
    network?: number;
    behavior?: number;
    [key: string]: number | undefined;
  };
}

export interface EvidenceItem {
  category: string;
  message: string;
  severity: string;
  metric?: unknown;
  baseline?: unknown;
  feature?: string;
}

export interface BitcoinInvestigationTransaction {
  txid: string;
  timestamp: string;
  input_addresses: string[];
  output_addresses: string[];
  input_amounts: number[];
  output_amounts: number[];
  fee: number;
  script_type: string;
  total_input_amount?: number | null;
  total_output_amount?: number | null;
  is_input: boolean;
  is_output: boolean;
}

export interface BitcoinInvestigationNetworkObservation {
  txid: string;
  timestamp: string;
  src_ip: string;
  dst_ip: string;
  src_port: number;
  dst_port: number;
  geo_country: string;
  asn: string;
}

export interface BitcoinInvestigationGraphSummary {
  direct_neighbor_count: number;
  transaction_count: number;
  ip_count: number;
  asn_count: number;
  country_count: number;
}

export interface WalletInvestigationResponse {
  wallet: WalletSummary;
  risk?: RiskDossier | null;
  evidence: EvidenceItem[];
  transactions: BitcoinInvestigationTransaction[];
  network_observations: BitcoinInvestigationNetworkObservation[];
  graph_summary: BitcoinInvestigationGraphSummary;
  total_transactions: number;
  total_network_observations: number;
}

export interface ModelFeatureImportance {
  name: string;
  importance: number;
  rank: number;
}

export interface ModelMetricsResponse {
  status?: 'evaluated' | 'not_evaluated';
  data_source?: 'synthetic';
  methodology?: string;
  profiles?: Record<string, {
    data_source: 'synthetic';
    seeds: Array<{
      data_source: 'synthetic'; seed: number; n_transactions: number;
      test_positive_count: number;
      tables: Record<string, {
        data_source: 'synthetic'; test_wallet_count: number; test_positive_count: number;
        metrics: Record<string, { value: number | null; ci95: [number, number] | null }>;
        calibration_bins?: Array<{
          lower: number; upper: number; count: number;
          mean_probability: number | null; mean_probability_ci95: [number, number] | null;
          observed_fraction: number | null; observed_fraction_ci95: [number, number] | null;
        }>;
        validation_threshold?: number | null;
      }>;
    }>;
    mean_spread: Record<string, Record<string, number | null>>;
  }>;
  sparse?: Record<string, unknown>;
  adversarial_transfer?: Record<string, unknown>;
  label_shuffle?: Record<string, unknown>;
  expansion_efficiency?: Record<string, unknown>;
  reproducibility?: Record<string, unknown>;
  scale?: Record<string, unknown>;
  real_public?: Record<string, unknown>;
  model_name?: string;
  model_version?: string;
  accuracy?: number;
  precision?: number;
  recall?: number;
  f1?: number;
  f1_score?: number;
  roc_auc?: number;
  train_samples?: number;
  test_samples?: number;
  total_samples?: number;
  evaluated_at?: string;
  evaluation_methodology?: string;
  class_distribution?: Record<string, number>;
  confusion_matrix?: number[][];
  confusion_matrix_labels?: string[];
}

export interface AlertRecord {
  alert_id?: string;
  account_id?: string;
  wallet_address?: string;
  transaction_id?: string;
  timestamp?: string;
  severity?: string;
  risk_level?: string;
  classification?: string;
  risk_score?: number;
  alert_type?: string;
  reason?: string;
  primary_reason?: string;
  status?: string;
}

// ==========================================
// Phase 5 & 6 Bitcoin Investigation Graph Types
// ==========================================

export interface GraphNode {
  id: string;
  type: string; // 'wallet' | 'transaction' | 'ip' | 'asn' | 'country' | 'entity'
  label: string;
  risk_score?: number | null;
  risk_level?: string | null;
  anomaly_score?: number | null;
  anomaly_percentile?: number | null;
  is_outlier?: boolean | null;
  alert_id?: string | null;
  metadata?: Record<string, unknown>;
  // ForceGraph runtime properties
  x?: number;
  y?: number;
  z?: number;
  vx?: number;
  vy?: number;
  vz?: number;
  val?: number;
}

export interface GraphLink {
  source: string | GraphNode;
  target: string | GraphNode;
  type: 'input' | 'output' | 'counterparty' | 'network_observation' | string;
  metadata?: Record<string, unknown>;
  // ForceGraph runtime properties
  is_flagged?: boolean;
}

export interface GraphMeta {
  center?: string | null;
  hops?: number | null;
  node_count: number;
  edge_count: number;
  truncated: boolean;
  query_time_ms?: number | null;
  filter_applied?: Record<string, unknown> | null;
}

export interface GraphSubgraphResponse {
  nodes: GraphNode[];
  links: GraphLink[];
  meta: GraphMeta;
}

export interface GraphStatsResponse {
  status: string;
  total_nodes: number;
  total_edges: number;
  wallet_nodes: number;
  transaction_nodes: number;
  ip_nodes: number;
  asn_nodes: number;
  country_nodes: number;
  entity_nodes: number;
  input_edges: number;
  output_edges: number;
  counterparty_edges: number;
  network_observation_edges: number;
  density: number;
  is_deterministic?: boolean;
  built_at?: string | null;
  source_dataset_records?: number | null;
}

// Alias for requested name
export type GraphStats = GraphStatsResponse;

export interface SearchResultItem {
  id: string;
  type: string;
  label: string;
  match_field: string;
  risk_score?: number | null;
  risk_level?: string | null;
  metadata?: Record<string, unknown>;
}

// Alias for requested name
export type GraphSearchResult = SearchResultItem;

export interface GraphSearchResponse {
  query: string;
  total_matches: number;
  results: SearchResultItem[];
}

export interface GraphEntityDetails {
  id: string;
  type: string;
  label: string;
  risk_score?: number | null;
  risk_level?: string | null;
  anomaly_score?: number | null;
  anomaly_percentile?: number | null;
  is_outlier?: boolean | null;
  alert_id?: string | null;
  in_degree: number;
  out_degree: number;
  total_degree: number;
  attributes: Record<string, unknown>;
}

export interface PathStep {
  step_index: number;
  from_node: string;
  to_node: string;
  edge_type: string;
  direction_reversed: boolean;
  metadata: Record<string, unknown>;
  explanation: string;
}

export interface GraphPathResponse {
  found: boolean;
  source: string;
  target: string;
  path_length?: number | null;
  nodes: GraphNode[];
  links: GraphLink[];
  path_sequence: string[];
  traversal_mode?: 'directed' | 'undirected' | null;
  steps: PathStep[];
  disclaimer: string;
}

export interface EvidenceReason {
  category: string;
  feature: string;
  value: unknown;
  baseline: unknown;
  explanation: string;
}

export interface SignedContribution {
  feature: string;
  value: number;
  shap: number;
}

export interface DeviationItem {
  feature: string;
  value: number;
  population_percentile: number;
  deviation_from_median: number;
}

export interface AlertExplanation {
  status: string;
  method?: string | null;
  base_value?: number | null;
  model_output?: number | null;
  all_shap_sum?: number | null;
  top_contributions: SignedContribution[];
  model_version?: string | null;
  model_file_sha256?: string | null;
  deviation_label: string;
  deviation_explanation: DeviationItem[];
}

export interface LedgerItem {
  id: string;
  group: 'Behavioural' | 'Structural' | 'Network/Contextual';
  statement: string;
  value: number | string | null;
  baseline: number | string | null;
  evidence_type: 'direct' | 'inferred' | 'contextual';
  source_txids: string[];
  confidence: number;
  reference: string;
  caveat_codes: string[];
}

export interface EvidenceLedger {
  behavioural: LedgerItem[];
  structural: LedgerItem[];
  network_contextual: LedgerItem[];
}

export interface Sufficiency {
  score: number;
  label: 'LOW' | 'MEDIUM' | 'HIGH';
  components: Record<string, number>;
}

export interface BlindSpot {
  code: string;
  text: string;
  reason: string;
}

export interface AlertProvenance {
  dataset_sha256: string;
  parser_version: string;
  model_version: string;
  model_file_sha256: string | null;
  rule_versions: string[];
  run_id: string;
  run_at: string;
  data_source: string;
}

export interface AlertChangeResponse {
  status: 'changed' | 'unchanged' | 'no_previous_run';
  previous_run_id?: string;
  current_run_id?: string;
  previous_priority?: number;
  current_priority?: number;
  previous_tier?: string;
  current_tier?: string;
  feature_movements?: { feature: string; previous: number; current: number; delta: number }[];
  features_appeared?: string[];
  features_disappeared?: string[];
  evidence_appeared?: string[];
  evidence_disappeared?: string[];
  explanation?: string;
}

export interface AlertDetailResponse {
  alert_id: string;
  rank?: number;
  wallet_address: string;
  risk_score: number;
  confidence: number;
  risk_level: string;
  anomaly_score: number;
  anomaly_percentile?: number;
  subscores?: {
    anomaly?: number;
    activity?: number;
    network?: number;
    behavior?: number;
  };
  reasons: EvidenceReason[];
  feature_metrics?: Record<string, unknown>;
  transaction_summary?: {
    total_transactions?: number;
    total_input_btc?: number;
    total_output_btc?: number;
    first_seen?: string;
    last_seen?: string;
  };
  network_summary?: {
    unique_ip_count?: number;
    unique_country_count?: number;
    unique_asn_count?: number;
  };
  explanation?: AlertExplanation;
  evidence_ledger?: EvidenceLedger;
  sufficiency?: Sufficiency;
  blind_spots?: BlindSpot[];
  provenance?: AlertProvenance;
  how_to_read_this?: string;
}

export interface SparseExpandRequest {
  max_hops?: number;
  max_nodes?: number;
  epsilon?: number;
}

export interface TransactionDNA {
  vector: Record<string, number>;
  percentiles: Record<string, number | null>;
  nearest_pattern: string | null;
  similarity: number | null;
  explanation: string;
}

export interface SparseAddedNeighbour {
  wallet: string;
  via: string;
  hop: number;
  edge_id: string;
  evidence_type: 'direct' | 'inferred' | 'contextual';
  relevance: number;
  priority_contribution: number;
  reason: string;
}

export interface SparseExpansionLog {
  nodes_inspected: number;
  edges_inspected: number;
  useful_evidence_items_found: number;
  expansion_efficiency: number;
  stop_reason: 'hop_limit' | 'node_budget' | 'epsilon' | 'no_relevant_neighbors' | 'hub_cap' | 'sufficiency_not_low';
  added_neighbors: SparseAddedNeighbour[];
}

export interface SparseCounterfactual {
  original_priority: number;
  original_tier: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
  removals: Array<{ edge_id: string; priority_without: number; delta: number; tier_without: string }>;
  all_top_k_without: number;
  all_top_k_delta: number;
  fragile: boolean;
}

export interface SparseExpansionResponse {
  wallet: string;
  dna: TransactionDNA;
  sufficiency_before: Sufficiency;
  sufficiency_after: Sufficiency;
  expansion_log: SparseExpansionLog;
  previous_priority: number;
  new_priority: number;
  previous_tier: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
  new_tier: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
  counterfactual: SparseCounterfactual;
  fragile: boolean;
  next_best_actions: Array<{ action: string; justification: string; evidence_item_id: string }>;
  blind_spots: BlindSpot[];
  provenance: Record<string, unknown>;
  how_to_read_this: string;
}

// ==========================================
// Phase 9 Behavioral Wallet Clustering Types
// ==========================================

export interface ClusterProfile {
  cluster_id: number;
  label: string;
  description: string;
  wallet_count: number;
  average_risk_score: number;
  anomaly_rate: number;
  centroid_distance_mean: number;
  centroid_distance_median: number;
  top_differentiating_features: string[];
  centroid_summary: Record<string, number>;
}

export interface ClusteringDiagnostics {
  k_values: number[];
  inertias: Record<string, number>;
  silhouette_scores: Record<string, number>;
  selected_k: number;
  selected_k_silhouette: number;
}

export interface ClusterProfilesResponse {
  total_clusters: number;
  total_wallets: number;
  clustering_algorithm: string;
  diagnostics: ClusteringDiagnostics;
  clusters: ClusterProfile[];
}

export interface WalletClusterAssignment {
  wallet_address: string;
  cluster_id: number;
  cluster_label: string;
  distance_to_centroid: number;
  pca_x: number;
  pca_y: number;
}

export interface ClusterDetailResponse {
  cluster: ClusterProfile;
  total_wallets: number;
  returned_count: number;
  offset: number;
  limit: number;
  wallets: WalletClusterAssignment[];
}

export interface WalletClusterDetailResponse {
  wallet_address: string;
  cluster_id: number;
  cluster_label: string;
  distance_to_centroid: number;
  pca_x: number;
  pca_y: number;
  cluster_profile: ClusterProfile;
}

export interface SimilarWallet {
  wallet_address: string;
  similarity_score: number;
  similarity_percent: number;
  cluster_id: number;
  cluster_label: string;
  distance_to_centroid: number;
  shared_behavioral_traits: string[];
}

export interface SimilarWalletsResponse {
  target_wallet: string;
  target_cluster_id: number;
  target_cluster_label: string;
  total_candidates: number;
  returned_count: number;
  similar_wallets: SimilarWallet[];
}
