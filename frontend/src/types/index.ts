export interface User {
  id: string;
  email: string;
  display_name: string;
  tenant_id: string;
  organization_name: string;
  role: string;
}

export interface Project {
  id: string;
  tenant_id: string;
  workspace_id: string;
  workspace_name?: string;
  name: string;
  description: string;
  active_graph_snapshot_id?: string | null;
  created_at: string;
}

export interface EntityNode {
  entity_id: string;
  entity_type: string;
  display_name: string;
  source_system: string;
  source_version?: string;
  freshness_state?: string;
  attributes: Record<string, unknown>;
}

export interface RelationshipEdge {
  relationship_id: string;
  source_entity_id: string;
  target_entity_id: string;
  relationship_type: string;
  verification_status: string;
  evidence_ids: string[];
  confidence?: number;
}

export interface EvidenceRecord {
  evidence_id: string;
  source_type: string;
  external_source_id: string;
  source_version: string;
  locator: Record<string, unknown>;
  excerpt: string;
  extractor: string;
  extractor_version: string;
  observed_at: string;
  status: string;
}

export interface SearchChunk {
  chunk_id: string;
  score: number;
  source_type: string;
  file_path?: string;
  symbol_fqn?: string;
  line_start?: number;
  line_end?: number;
  source_version?: string;
  evidence_id?: string;
  excerpt: string;
}

export interface ImpactItem {
  entity_id: string;
  entity_name: string;
  entity_type: string;
  impact_category: string;
  verification_status: string;
  hop_count: number;
  relationship_type: string;
  path_names: string[];
  evidence_ids: string[];
  reason: string;
}

export interface ImpactAnalysisResult {
  analysis_id: string;
  base_graph_version_id: string | null;
  change_description: string;
  status: string;
  summary: string;
  impacts: ImpactItem[];
  tests_to_review: { entity_id: string; name: string; path?: string }[];
  coverage_gaps: string[];
  warnings: string[];
  evidence: Record<string, EvidenceRecord>;
  created_at: string;
}
