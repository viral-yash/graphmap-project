import React, { useEffect, useState } from 'react';
import {
  Activity,
  Database,
  FileText,
  GitBranch,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Network,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
} from 'lucide-react';
import { apiFetch, getToken, setToken } from './api/client';
import { CallFlow } from './components/CallFlow';
import { GraphCanvas } from './components/GraphCanvas';
import type {
  EntityNode,
  EvidenceRecord,
  ImpactAnalysisResult,
  Project,
  RelationshipEdge,
  SearchChunk,
  User,
} from './types';

type Tab = 'overview' | 'graph' | 'search' | 'impact' | 'sources' | 'jobs' | 'audit';

function statusBadge(status: string) {
  const s = status.toUpperCase();
  if (s === 'VERIFIED' || s === 'HUMAN_CONFIRMED' || s === 'DIRECT_VERIFIED' || s === 'COMPLETED' || s === 'PUBLISHED') {
    return <span className="badge badge-green">{s}</span>;
  }
  if (s === 'TRANSITIVE_VERIFIED' || s === 'READY' || s === 'RETAINED') {
    return <span className="badge badge-blue">{s}</span>;
  }
  if (s === 'INFERRED' || s === 'POSSIBLE' || s === 'STALE' || s === 'RUNNING') {
    return <span className="badge badge-amber">{s}</span>;
  }
  return <span className="badge badge-red">{s}</span>;
}

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login');
  const [email, setEmail] = useState('admin@ecip.local');
  const [password, setPassword] = useState('ecip1234');
  const [displayName, setDisplayName] = useState('');
  const [orgName, setOrgName] = useState('');
  const [authError, setAuthError] = useState('');

  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string>('');
  const [tab, setTab] = useState<Tab>('overview');
  const [notice, setNotice] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  // Project data states
  const [overview, setOverview] = useState<any>(null);
  const [projectSummary, setProjectSummary] = useState<any>(null);
  const [graphNodes, setGraphNodes] = useState<EntityNode[]>([]);
  const [graphEdges, setGraphEdges] = useState<RelationshipEdge[]>([]);
  const [entityFilter, setEntityFilter] = useState('');
  const [graphQuery, setGraphQuery] = useState('');
  const [graphLimited, setGraphLimited] = useState(false);
  useEffect(() => {
    setSelectedNode(null);
    setSelectedDeps(null);
  }, [activeProjectId, graphQuery, entityFilter]);
  const [selectedNode, setSelectedNode] = useState<EntityNode | null>(null);
  const [selectedDeps, setSelectedDeps] = useState<any>(null);

  const [searchQuery, setSearchQuery] = useState('payments charge idempotency');
  const [searchResult, setSearchResult] = useState<{
    status: string;
    summary: string;
    entities: EntityNode[];
    chunks: SearchChunk[];
    evidence: Record<string, EvidenceRecord>;
    coverage_gaps: string[];
  } | null>(null);

  const [impactDesc, setImpactDesc] = useState('Add required Idempotency-Key validation to POST /api/v1/payments/charge');
  const [impactResult, setImpactResult] = useState<ImpactAnalysisResult | null>(null);
  const [impactHistory, setImpactHistory] = useState<ImpactAnalysisResult[]>([]);

  const [connections, setConnections] = useState<any[]>([]);
  const [repos, setRepos] = useState<any[]>([]);
  const [docs, setDocs] = useState<any[]>([]);
  const [localRepoName, setLocalRepoName] = useState('local/sample-service');
  const [localRepoPath, setLocalRepoPath] = useState('');
  const [scanProgress, setScanProgress] = useState(0);
  const [scanning, setScanning] = useState(false);

  const [jobs, setJobs] = useState<any[]>([]);
  const [snapshots, setSnapshots] = useState<any[]>([]);
  const [auditEvents, setAuditEvents] = useState<any[]>([]);
  const [mcpTokens, setMcpTokens] = useState<any[]>([]);
  const [newMcpLabel, setNewMcpLabel] = useState('antigravity-local');
  const [createdRawToken, setCreatedRawToken] = useState<string | null>(null);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setBooting(false);
      return;
    }
    apiFetch<User>('/api/v1/auth/me')
      .then((u) => {
        setUser(u);
      })
      .catch(() => {
        setToken(null);
      })
      .finally(() => setBooting(false));
  }, []);

  useEffect(() => {
    if (!user) return;
    apiFetch<{ items: Project[] }>('/api/v1/projects')
      .then((res) => {
        setProjects(res.items);
        if (res.items.length > 0 && !activeProjectId) {
          setActiveProjectId(res.items[0].id);
        }
      })
      .catch((e) => setNotice({ type: 'err', text: e.message }));
  }, [user]);

  useEffect(() => {
    if (!user || !activeProjectId) return;
    loadProjectTabData(tab, activeProjectId);
  }, [user, activeProjectId, tab, entityFilter, graphQuery]);

  async function loadProjectTabData(currentTab: Tab, projectId: string) {
    setNotice(null);
    try {
      if (currentTab === 'overview') {
        const [data, sum] = await Promise.all([
          apiFetch(`/api/v1/projects/${projectId}/overview`),
          apiFetch(`/api/v1/projects/${projectId}/summary`),
        ]);
        setOverview(data);
        setProjectSummary(sum);
      } else if (currentTab === 'graph') {
        const q = new URLSearchParams();
        if (entityFilter) q.set('entity_type', entityFilter);
        if (graphQuery) q.set('q', graphQuery);
        const data = await apiFetch<{ nodes: EntityNode[]; edges: RelationshipEdge[]; truncated?: boolean }>(
          `/api/v1/projects/${projectId}/graph?${q}`
        );
        setGraphLimited(!!data.truncated);
        setGraphNodes(data.nodes);
        setGraphEdges(data.edges);
      } else if (currentTab === 'impact') {
        const data = await apiFetch<{ items: ImpactAnalysisResult[] }>(
          `/api/v1/projects/${projectId}/impact-analyses`
        );
        setImpactHistory(data.items);
      } else if (currentTab === 'sources') {
        const [c, r, d] = await Promise.all([
          apiFetch<{ items: any[] }>(`/api/v1/projects/${projectId}/connections`),
          apiFetch<{ items: any[] }>(`/api/v1/projects/${projectId}/repositories`),
          apiFetch<{ items: any[] }>(`/api/v1/projects/${projectId}/documents`),
        ]);
        setConnections(c.items);
        setRepos(r.items);
        setDocs(d.items);
      } else if (currentTab === 'jobs') {
        const [j, s] = await Promise.all([
          apiFetch<{ items: any[] }>(`/api/v1/projects/${projectId}/jobs`),
          apiFetch<{ items: any[] }>(`/api/v1/projects/${projectId}/graph-versions`),
        ]);
        setJobs(j.items);
        setSnapshots(s.items);
      } else if (currentTab === 'audit') {
        const [a, t] = await Promise.all([
          apiFetch<{ items: any[] }>('/api/v1/audit-events'),
          apiFetch<{ items: any[] }>('/api/v1/mcp-tokens'),
        ]);
        setAuditEvents(a.items);
        setMcpTokens(t.items);
      }
    } catch (e: any) {
      setNotice({ type: 'err', text: e.message });
    }
  }

  async function handleAuth(e: React.FormEvent) {
    e.preventDefault();
    setAuthError('');
    try {
      const path = authMode === 'login' ? '/api/v1/auth/login' : '/api/v1/auth/register';
      const body =
        authMode === 'login'
          ? { email, password }
          : { email, password, display_name: displayName, organization_name: orgName };
      const res = await apiFetch<{ access_token: string; user: User }>(path, {
        method: 'POST',
        body: JSON.stringify(body),
      });
      setToken(res.access_token);
      setUser(res.user);
    } catch (err: any) {
      setAuthError(err.message);
    }
  }

  function handleLogout() {
    setToken(null);
    setUser(null);
    setProjects([]);
    setActiveProjectId('');
  }

  async function handleSelectNode(node: EntityNode) {
    setSelectedNode(node);
    if (!activeProjectId) return;
    try {
      const deps = await apiFetch(
        `/api/v1/projects/${activeProjectId}/entities/${node.entity_id}/dependencies?max_depth=2`
      );
      setSelectedDeps(deps);
    } catch {
      setSelectedDeps(null);
    }
  }

  async function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    if (!activeProjectId) return;
    setNotice(null);
    try {
      const res = await apiFetch<any>(`/api/v1/projects/${activeProjectId}/search`, {
        method: 'POST',
        body: JSON.stringify({ query: searchQuery, limit: 20 }),
      });
      setSearchResult(res);
    } catch (err: any) {
      setNotice({ type: 'err', text: err.message });
    }
  }

  async function handleRunImpact(e: React.FormEvent) {
    e.preventDefault();
    if (!activeProjectId) return;
    setNotice(null);
    try {
      const res = await apiFetch<ImpactAnalysisResult>(
        `/api/v1/projects/${activeProjectId}/impact-analyses`,
        {
          method: 'POST',
          body: JSON.stringify({ change_description: impactDesc, max_depth: 4 }),
        }
      );
      setImpactResult(res);
      setImpactHistory((prev) => [res, ...prev]);
    } catch (err: any) {
      setNotice({ type: 'err', text: err.message });
    }
  }

  async function handleScanLocal(e: React.FormEvent) {
    e.preventDefault();
    if (!activeProjectId || !localRepoPath.trim()) return;
    setScanProgress(0);
    setScanning(true);
    setNotice(null);
    try {
      let res = await apiFetch<any>(
        `/api/v1/projects/${activeProjectId}/repositories/scan-local`,
        {
          method: 'POST',
          body: JSON.stringify({ full_name: localRepoName, local_path: localRepoPath, background: true }),
        }
      );
      while (res.status === 'QUEUED' || res.status === 'RUNNING') {
        setScanProgress(res.progress ?? 0);
        await new Promise(resolve => setTimeout(resolve, 1200));
        res = await apiFetch<any>(`/api/v1/projects/${activeProjectId}/jobs/${res.job_id}`);
      }
      if (res.status !== 'COMPLETED') throw new Error('Scan failed. Check Jobs & Snapshots.');
      await loadProjectTabData('sources', activeProjectId);
      setNotice({
        type: 'ok',
        text: res.summary.unchanged ? 'No changes detected.' :
          `Indexed ${res.summary.files_scanned} files · ${res.summary.files_reused} reused · ${res.summary.snapshot_entities} entities in snapshot`,
      });
    } catch (err: any) {
      setNotice({ type: 'err', text: err.message });
    } finally {
      setScanning(false);
    }
  }

  async function handleUploadDoc(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !activeProjectId) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      await apiFetch(`/api/v1/projects/${activeProjectId}/documents`, {
        method: 'POST',
        body: fd,
      });
      setNotice({ type: 'ok', text: `Uploaded and indexed ${file.name}` });
      loadProjectTabData('sources', activeProjectId);
    } catch (err: any) {
      setNotice({ type: 'err', text: err.message });
    }
    e.target.value = '';
  }

  async function handleCreateMcpToken(e: React.FormEvent) {
    e.preventDefault();
    try {
      const res = await apiFetch<{ token: string }>('/api/v1/mcp-tokens', {
        method: 'POST',
        body: JSON.stringify({ label: newMcpLabel }),
      });
      setCreatedRawToken(res.token);
      loadProjectTabData('audit', activeProjectId);
    } catch (err: any) {
      setNotice({ type: 'err', text: err.message });
    }
  }

  async function handleRevokeMcpToken(id: string) {
    try {
      await apiFetch(`/api/v1/mcp-tokens/${id}`, { method: 'DELETE' });
      loadProjectTabData('audit', activeProjectId);
    } catch (err: any) {
      setNotice({ type: 'err', text: err.message });
    }
  }

  if (booting) {
    return <div className="auth-shell muted">Loading ECIP local workspace…</div>;
  }

  if (!user) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <div className="brand-mark" style={{ marginBottom: 8 }}>
            <span className="brand-badge"><Network size={18} /></span>
            <span>ECIP</span>
          </div>
          <p className="muted" style={{ marginTop: 0, marginBottom: 20 }}>
            Enterprise Context Intelligence Platform — Local Mode
          </p>

          {authError && <div className="alert alert-err">{authError}</div>}

          <form onSubmit={handleAuth}>
            {authMode === 'register' && (
              <>
                <div className="field">
                  <label>Full Name</label>
                  <input className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
                </div>
                <div className="field">
                  <label>Organization Name</label>
                  <input className="input" value={orgName} onChange={(e) => setOrgName(e.target.value)} required />
                </div>
              </>
            )}
            <div className="field">
              <label>Email</label>
              <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            </div>
            <div className="field">
              <label>Password</label>
              <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </div>
            <button className="btn btn-primary" style={{ width: '100%', marginTop: 6 }} type="submit">
              {authMode === 'login' ? 'Sign In to Local ECIP' : 'Create Organization'}
            </button>
          </form>

          <div style={{ marginTop: 16, display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
            <span className="muted">Demo: admin@ecip.local / ecip1234</span>
            <button
              className="btn"
              style={{ padding: '4px 10px', fontSize: 12 }}
              onClick={() => setAuthMode(authMode === 'login' ? 'register' : 'login')}
            >
              {authMode === 'login' ? 'Register' : 'Back to Login'}
            </button>
          </div>
        </div>
      </div>
    );
  }

  const navItems: { id: Tab; label: string; icon: React.ReactNode }[] = [
    { id: 'overview', label: 'Overview', icon: <LayoutDashboard size={16} /> },
    { id: 'graph', label: 'Graph Explorer', icon: <Network size={16} /> },
    { id: 'search', label: 'Search & Q&A', icon: <Search size={16} /> },
    { id: 'impact', label: 'Impact Analysis', icon: <Sparkles size={16} /> },
    { id: 'sources', label: 'Sources & Repos', icon: <GitBranch size={16} /> },
    { id: 'jobs', label: 'Jobs & Snapshots', icon: <Activity size={16} /> },
    { id: 'audit', label: 'Audit & MCP', icon: <ShieldCheck size={16} /> },
  ];

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-mark">
          <span className="brand-badge"><Network size={18} /></span>
          <div>
            <div>ECIP</div>
            <div style={{ fontSize: 10, color: '#8ea3cc', fontWeight: 500 }}>LOCAL WORKSPACE</div>
          </div>
        </div>

        <nav className="nav-list">
          {navItems.map((item) => (
            <button
              key={item.id}
              className={`nav-btn ${tab === item.id ? 'active' : ''}`}
              onClick={() => setTab(item.id)}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </nav>

        <div style={{ marginTop: 'auto', borderTop: '1px solid var(--border)', paddingTop: 12 }}>
          <div style={{ fontSize: 12, fontWeight: 600 }}>{user.display_name}</div>
          <div className="muted" style={{ fontSize: 11, marginBottom: 8 }}>
            {user.organization_name} · {user.role}
          </div>
          <button className="btn" style={{ width: '100%', fontSize: 12 }} onClick={handleLogout}>
            <LogOut size={14} /> Sign Out
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span className="muted" style={{ fontSize: 12 }}>Project:</span>
            <select
              className="select"
              style={{ width: 'auto', minWidth: 220, padding: '6px 10px' }}
              value={activeProjectId}
              onChange={(e) => setActiveProjectId(e.target.value)}
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <span className="badge badge-blue">Local-Only · No Cloud Deployment</span>
        </header>

        <main className="content">
          {notice && (
            <div className={`alert ${notice.type === 'ok' ? 'alert-ok' : 'alert-err'}`}>
              {notice.text}
            </div>
          )}

          {tab === 'overview' && overview && (
            <div>
              <h1 className="page-title">{overview.project?.name || 'Project Overview'}</h1>
              <p className="muted" style={{ marginTop: 0, marginBottom: 20 }}>
                {overview.project?.description}
              </p>

              {overview.stale_repositories?.length > 0 && (
                <div className="card" role="alert" style={{ marginBottom: 16 }}>
                  <strong>Index update available · {overview.current_parser_version}</strong>
                  <p>Rescan these repositories in Sources using their existing names to refresh call paths and evidence.</p>
                  <div>{overview.stale_repositories.join(', ')}</div>
                  <button className="btn" onClick={() => setTab('sources')}>Open Sources</button>
                </div>
              )}
              {projectSummary && (
                <div className="card" style={{ marginBottom: 20 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <h3 style={{ margin: 0 }}>What This Project Does</h3>
                    {statusBadge(projectSummary.status === 'OK' ? 'VERIFIED' : projectSummary.status)}
                  </div>
                  <p style={{ marginTop: 0, marginBottom: 12 }}>{projectSummary.overview}</p>

                  {projectSummary.languages?.length > 0 && (
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
                      {projectSummary.languages.map((l: any) => (
                        <span key={l.language} className="badge badge-blue">
                          {l.language} · {l.files} file{l.files === 1 ? '' : 's'}
                        </span>
                      ))}
                    </div>
                  )}

                  {projectSummary.repositories?.length > 0 && (
                    <table className="table" style={{ marginBottom: 10 }}>
                      <thead>
                        <tr>
                          <th>Repository</th>
                          <th>Summary</th>
                          <th>Key Symbols</th>
                          <th>Source</th>
                        </tr>
                      </thead>
                      <tbody>
                        {projectSummary.repositories.map((r: any) => (
                          <tr key={r.id}>
                            <td>
                              <strong>{r.full_name}</strong>
                              <div className="muted" style={{ fontSize: 11 }}>{r.entity_count} entities</div>
                            </td>
                            <td style={{ fontSize: 13 }}>{r.summary}</td>
                            <td style={{ fontSize: 12 }}>
                              {(r.key_symbols || []).slice(0, 4).map((s: string) => (
                                <span key={s} className="badge badge-purple" style={{ marginRight: 4, marginBottom: 4 }}>
                                  {s}
                                </span>
                              ))}
                            </td>
                            <td><span className="badge badge-green">{r.summary_source}</span></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}

                  {projectSummary.coverage?.gaps?.length > 0 && (
                    <div className="muted" style={{ fontSize: 12 }}>
                      <strong>Notes & Coverage:</strong> {projectSummary.coverage.gaps.join(' • ')}
                    </div>
                  )}
                </div>
              )}

              <div className="grid-4">
                <div className="card">
                  <div className="muted" style={{ fontSize: 12 }}>Graph Entities</div>
                  <div className="stat-value">{overview.counts.entities}</div>
                  <div className="muted" style={{ fontSize: 11 }}>Canonical versioned nodes</div>
                </div>
                <div className="card">
                  <div className="muted" style={{ fontSize: 12 }}>Relationships</div>
                  <div className="stat-value">{overview.counts.relationships}</div>
                  <div className="muted" style={{ fontSize: 11 }}>
                    {overview.counts.verified_edges} verified · {overview.counts.inferred_edges} inferred
                  </div>
                </div>
                <div className="card">
                  <div className="muted" style={{ fontSize: 12 }}>Repositories</div>
                  <div className="stat-value">{overview.counts.repositories}</div>
                  <div className="muted" style={{ fontSize: 11 }}>{overview.counts.documents} documents indexed</div>
                </div>
                <div className="card">
                  <div className="muted" style={{ fontSize: 12 }}>Impact Reports</div>
                  <div className="stat-value">{overview.counts.impact_analyses}</div>
                  <div className="muted" style={{ fontSize: 11 }}>{overview.counts.jobs} ingestion jobs</div>
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Entities by Type</h3>
                  <table className="table">
                    <thead><tr><th>Type</th><th>Count</th></tr></thead>
                    <tbody>
                      {Object.entries(overview.entities_by_type).map(([t, c]) => (
                        <tr key={t}>
                          <td><span className="badge badge-purple">{t}</span></td>
                          <td>{String(c)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Active Graph Snapshot</h3>
                  {overview.active_snapshot ? (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      <div>Snapshot ID: <code>{overview.active_snapshot.id}</code></div>
                      <div>Version: <strong>v{overview.active_snapshot.version_no}</strong> {statusBadge(overview.active_snapshot.status)}</div>
                      <div>Ontology: <code>{overview.active_snapshot.ontology_version}</code></div>
                      <div>Parser: <code>{overview.active_snapshot.parser_version}</code></div>
                      {overview.retention && (
                        <div className="muted" style={{ fontSize: 12 }}>
                          History: {overview.retention.retained} retained · {overview.retention.pinned} pinned<br />
                          {overview.retention.keep
                            ? `Automatic cleanup keeps ${overview.retention.keep} unpinned snapshots`
                            : "Automatic cleanup is off"}
                        </div>
                      )}
                      <div className="muted" style={{ fontSize: 12 }}>
                        Published: {new Date(overview.active_snapshot.published_at).toLocaleString()}
                      </div>
                    </div>
                  ) : (
                    <p className="muted">No published snapshot yet.</p>
                  )}
                </div>
              </div>
            </div>
          )}

          {tab === 'graph' && (
            <div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
                <div>
                  <h1 className="page-title">Knowledge Graph Explorer</h1>
                  <p className="muted" style={{ margin: 0 }}>Click any node to inspect relationships and source evidence.</p>
                </div>
                <select
                  className="select"
                  style={{ width: 200 }}
                  value={entityFilter}
                  onChange={(e) => setEntityFilter(e.target.value)}
                >
                  <option value="">All Entity Types</option>
                  {['Service', 'Endpoint', 'Event', 'Table', 'Test', 'JiraIssue', 'Document', 'File', 'Class', 'Function'].map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </div>

              <form onSubmit={event => {
                event.preventDefault();
                setGraphQuery(String(new FormData(event.currentTarget).get('query') || '').trim());
              }} style={{ marginBottom: 14 }}>
                <input className="input" aria-label="Find graph node" name="query" defaultValue={graphQuery}
                  placeholder="Find a function, endpoint or file" style={{ maxWidth: 320 }} />
                <button className="btn" type="submit">Find nodes</button>
                <span className="muted"> {graphNodes.length} nodes · {graphEdges.length} matching links
                  {graphLimited && ' · Partial view. Narrow the search.'}</span>
              </form>
              <div className="graph-layout">
                <GraphCanvas
                  nodes={graphNodes}
                  edges={graphEdges}
                  selectedId={selectedNode?.entity_id || null}
                  onSelect={handleSelectNode}
                />
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Entity Inspector</h3>
                  {!selectedNode ? (
                    <p className="muted">Select a node in the graph to inspect its metadata, connected paths, and evidence citations.</p>
                  ) : (
                    <div>
                      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                        <span className="badge badge-blue">{selectedNode.entity_type}</span>
                        <span className="muted" style={{ fontSize: 11 }}>{selectedNode.source_system}</span>
                      </div>
                      <h4 style={{ margin: '4px 0 10px' }}>{selectedNode.display_name}</h4>
                      <div className="code-block" style={{ marginBottom: 12 }}>
                        {JSON.stringify(selectedNode.attributes, null, 2)}
                      </div>
                      <CallFlow key={selectedNode.entity_id} project={activeProjectId} entity={selectedNode.entity_id} />
                      <h4>Connected Paths ({selectedDeps?.paths?.length || 0})</h4>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 280, overflowY: 'auto' }}>
                        {(selectedDeps?.paths || []).slice(0, 12).map((p: any, idx: number) => (
                          <div key={idx} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 8, fontSize: 12 }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                              <strong>{p.relationship_type}</strong>
                              {statusBadge(p.verification_status)}
                            </div>
                            <div className="muted">Hop {p.depth} · Target: <code>{p.target_entity_id}</code></div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {tab === 'search' && (
            <div>
              <h1 className="page-title">Enterprise Context Search & Q&A</h1>
              <p className="muted" style={{ marginTop: 0, marginBottom: 16 }}>
                Combines exact graph lookup with hybrid lexical/TF-IDF retrieval. Every claim links to source evidence.
              </p>
              <form onSubmit={handleSearch} style={{ display: 'flex', gap: 10, marginBottom: 18 }}>
                <input
                  className="input"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search services, endpoints, events, symbols, Jira keys, or docs…"
                />
                <button className="btn btn-primary" type="submit">
                  <Search size={15} /> Search
                </button>
              </form>

              {searchResult && (
                <div>
                  <div className="card" style={{ marginBottom: 16 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <strong>{searchResult.summary}</strong>
                      {statusBadge(searchResult.status === 'OK' ? 'VERIFIED' : searchResult.status)}
                    </div>
                    {searchResult.coverage_gaps.length > 0 && (
                      <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
                        Gap: {searchResult.coverage_gaps.join(' ')}
                      </div>
                    )}
                  </div>

                  <div className="grid-2">
                    <div className="card">
                      <h3 style={{ marginTop: 0 }}>Matched Entities ({searchResult.entities.length})</h3>
                      <table className="table">
                        <thead><tr><th>Name</th><th>Type</th><th>Source</th></tr></thead>
                        <tbody>
                          {searchResult.entities.map((ent) => (
                            <tr key={ent.entity_id}>
                              <td>{ent.display_name}</td>
                              <td><span className="badge badge-purple">{ent.entity_type}</span></td>
                              <td className="muted">{ent.source_system}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <div className="card">
                      <h3 style={{ marginTop: 0 }}>Evidence-Backed Chunks ({searchResult.chunks.length})</h3>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                        {searchResult.chunks.map((chk) => (
                          <div key={chk.chunk_id} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 10 }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 6 }}>
                              <code>{chk.file_path}</code>
                              <span className="badge badge-blue">score {chk.score}</span>
                            </div>
                            <div className="code-block">{chk.excerpt}</div>
                            <div className="muted" style={{ fontSize: 11, marginTop: 6 }}>
                              {chk.source_type} · lines {chk.line_start}-{chk.line_end} · version <code>{chk.source_version}</code>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'impact' && (
            <div>
              <h1 className="page-title">Change Impact Analysis</h1>
              <p className="muted" style={{ marginTop: 0, marginBottom: 16 }}>
                Describe a proposed change to trace direct, transitive, and inferred impacts with evidence paths.
              </p>

              <form onSubmit={handleRunImpact} className="card" style={{ marginBottom: 18 }}>
                <div className="field">
                  <label>Proposed Change Description</label>
                  <textarea
                    className="textarea"
                    value={impactDesc}
                    onChange={(e) => setImpactDesc(e.target.value)}
                    placeholder="e.g., Change response schema of POST /api/v1/payments/charge"
                  />
                </div>
                <button className="btn btn-primary" type="submit">
                  <Sparkles size={15} /> Run Impact Analysis
                </button>
              </form>

              {impactResult && (
                <div className="card" style={{ marginBottom: 18 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                    <h3 style={{ margin: 0 }}>Latest Analysis Report</h3>
                    {statusBadge(impactResult.status === 'OK' ? 'VERIFIED' : impactResult.status)}
                  </div>
                  <p style={{ marginTop: 0 }}>{impactResult.summary}</p>

                  <table className="table">
                    <thead>
                      <tr>
                        <th>Impacted Asset</th>
                        <th>Type</th>
                        <th>Category</th>
                        <th>Hops</th>
                        <th>Dependency Path</th>
                      </tr>
                    </thead>
                    <tbody>
                      {impactResult.impacts.map((imp) => (
                        <tr key={imp.entity_id}>
                          <td><strong>{imp.entity_name}</strong></td>
                          <td>{imp.entity_type}</td>
                          <td>{statusBadge(imp.impact_category)}</td>
                          <td>{imp.hop_count}</td>
                          <td className="muted" style={{ fontSize: 12 }}>{imp.path_names.join(' → ')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>

                  {impactResult.tests_to_review.length > 0 && (
                    <div style={{ marginTop: 14 }}>
                      <strong>Tests to Review:</strong>{' '}
                      {impactResult.tests_to_review.map((t) => (
                        <span key={t.entity_id} className="badge badge-green" style={{ marginRight: 6 }}>{t.name}</span>
                      ))}
                    </div>
                  )}

                  {impactResult.coverage_gaps.length > 0 && (
                    <div className="muted" style={{ marginTop: 12, fontSize: 12 }}>
                      <strong>Coverage Gaps:</strong> {impactResult.coverage_gaps.join(' • ')}
                    </div>
                  )}
                </div>
              )}

              {impactHistory.length > 0 && (
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Recent Reports</h3>
                  <table className="table">
                    <thead><tr><th>Change</th><th>Impacts</th><th>Created</th></tr></thead>
                    <tbody>
                      {impactHistory.map((h) => (
                        <tr key={h.analysis_id} style={{ cursor: 'pointer' }} onClick={() => setImpactResult(h)}>
                          <td>{h.change_description}</td>
                          <td>{h.impacts.length}</td>
                          <td className="muted">{new Date(h.created_at).toLocaleString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {tab === 'sources' && (
            <div>
              <h1 className="page-title">Sources, Local Repos & Documents</h1>
              <p className="muted" style={{ marginTop: 0, marginBottom: 18 }}>
                Enter a directory on the API host (in Docker, use /sources/repo-name) or upload MD/TXT/JSON/PDF documents directly into the active project graph.
              </p>

              <div className="grid-2" style={{ marginBottom: 18 }}>
                <form onSubmit={handleScanLocal} className="card">
                  <h3 style={{ marginTop: 0 }}>Scan Local Repository</h3>
                  <div className="field">
                    <label>Logical Repo Name</label>
                    <input className="input" value={localRepoName} onChange={(e) => setLocalRepoName(e.target.value)} required />
                  </div>
                  <div className="field">
                    <label>Local Directory Path</label>
                    <input
                      className="input"
                      value={localRepoPath}
                      onChange={(e) => setLocalRepoPath(e.target.value)}
                      placeholder="C:\Users\you\Desktop\my-service"
                      required
                    />
                  </div>
                  <button className="btn btn-primary" type="submit" disabled={scanning}>
                    <GitBranch size={15} /> {scanning ? `Scanning… ${scanProgress}%` : 'Scan & Publish Snapshot'}
                  </button>
                </form>

                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Upload Document</h3>
                  <p className="muted">Supports Markdown (.md), Text (.txt), JSON (.json), and PDF (.pdf) up to 10 MB.</p>
                  <label className="btn btn-primary" style={{ marginTop: 8 }}>
                    <Upload size={15} /> Choose File to Upload
                    <input type="file" accept=".md,.txt,.json,.pdf" onChange={handleUploadDoc} style={{ display: 'none' }} />
                  </label>
                  <div style={{ marginTop: 14 }}>
                    {docs.map((d) => (
                      <div key={d.id} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0', borderBottom: '1px solid var(--border)' }}>
                        <span><FileText size={13} style={{ marginRight: 6 }} />{d.filename}</span>
                        <span className="muted">{d.chunk_count} chunks</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Connected Sources ({connections.length})</h3>
                  <table className="table">
                    <thead><tr><th>Name</th><th>Provider</th><th>Status</th></tr></thead>
                    <tbody>
                      {connections.map((c) => (
                        <tr key={c.id}>
                          <td>{c.name}</td>
                          <td><code>{c.provider}</code></td>
                          <td>{statusBadge('VERIFIED')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Indexed Repositories ({repos.length})</h3>
                  <table className="table">
                    <thead><tr><th>Repository</th><th>Branch</th><th>Commit</th></tr></thead>
                    <tbody>
                      {repos.map((r) => (
                        <tr key={r.id}>
                          <td><strong>{r.full_name}</strong></td>
                          <td>{r.default_branch}</td>
                          <td><code>{r.last_commit_sha}</code></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {tab === 'jobs' && (
            <div className="grid-2">
              <div className="card">
                <h2 className="page-title" style={{ fontSize: 18 }}>Ingestion Jobs</h2>
                <table className="table">
                  <thead><tr><th>Type</th><th>Status</th><th>Progress</th><th>Created</th></tr></thead>
                  <tbody>
                    {jobs.map((j) => (
                      <tr key={j.id}>
                        <td><code>{j.job_type}</code></td>
                        <td>{statusBadge(j.status)}</td>
                        <td>{j.progress}%</td>
                        <td className="muted">{new Date(j.created_at).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="card">
                <h2 className="page-title" style={{ fontSize: 18 }}>Graph Snapshots</h2>
                <table className="table">
                  <thead><tr><th>Version</th><th>Status</th><th>Entities</th><th>Edges</th></tr></thead>
                  <tbody>
                    {snapshots.map((s) => (
                      <tr key={s.id}>
                        <td><strong>v{s.version_no}</strong></td>
                        <td>{statusBadge(s.status)}</td>
                        <td>{s.entity_count}</td>
                        <td>{s.relationship_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === 'audit' && (
            <div className="grid-2">
              <div className="card">
                <h2 className="page-title" style={{ fontSize: 18 }}>
                  <KeyRound size={16} style={{ marginRight: 6 }} /> MCP Access Tokens
                </h2>
                <p className="muted" style={{ fontSize: 12 }}>
                  Generate revocable read-only tokens to connect AI coding agents to <code>http://localhost:8000/mcp</code>.
                </p>
                <form onSubmit={handleCreateMcpToken} style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
                  <input className="input" value={newMcpLabel} onChange={(e) => setNewMcpLabel(e.target.value)} />
                  <button className="btn btn-primary" type="submit">Generate</button>
                </form>
                {createdRawToken && (
                  <div className="alert alert-ok">
                    Copy now (shown once): <code>{createdRawToken}</code>
                  </div>
                )}
                <table className="table">
                  <thead><tr><th>Label</th><th>Status</th><th></th></tr></thead>
                  <tbody>
                    {mcpTokens.map((t) => (
                      <tr key={t.id}>
                        <td>{t.label}</td>
                        <td>{t.revoked_at ? statusBadge('REVOKED') : statusBadge('VERIFIED')}</td>
                        <td>
                          {!t.revoked_at && (
                            <button className="btn btn-danger" style={{ padding: '4px 8px', fontSize: 11 }} onClick={() => handleRevokeMcpToken(t.id)}>
                              Revoke
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="card">
                <h2 className="page-title" style={{ fontSize: 18 }}>
                  <Database size={16} style={{ marginRight: 6 }} /> Audit Events
                </h2>
                <table className="table">
                  <thead><tr><th>Action</th><th>Resource</th><th>Time</th></tr></thead>
                  <tbody>
                    {auditEvents.map((a) => (
                      <tr key={a.id}>
                        <td><code>{a.action}</code></td>
                        <td className="muted">{a.resource_type}</td>
                        <td className="muted">{new Date(a.timestamp).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
