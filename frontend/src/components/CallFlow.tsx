import { useEffect, useState } from 'react';
import { apiFetch } from '../api/client';

type Flow = {
  steps: { path: string[]; names: string[]; status: string; relation: string; evidence_ids: string[] }[];
  truncated: boolean;
  evidence: Record<string, { locator: { path?: string; repository?: string; line_start?: number } }>;
};

export function CallFlow({ project, entity }: { project: string; entity: string }) {
  const [incoming, setIncoming] = useState(false);
  const [flow, setFlow] = useState<Flow>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setFlow(undefined);
    setFailed(false);
    apiFetch<Flow>(`/api/v1/projects/${project}/entities/${entity}/flow?incoming=${incoming}`,
      { signal: controller.signal }).then(data => {
        if (!controller.signal.aborted) setFlow(data);
      }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [project, entity, incoming]);
  return <section style={{ overflowWrap: 'anywhere' }}>
    <h4>Static call paths · up to 4 hops</h4>
    <select className="select" aria-label="Trace direction" value={incoming ? 'in' : 'out'}
      onChange={event => setIncoming(event.target.value === 'in')}>
      <option value="out">Calls from here</option>
      <option value="in">Callers leading here</option>
    </select>
    <p className="muted">Possible paths inferred from code. Runtime order may differ.</p>
    {failed ? 'Trace unavailable.' : !flow ? 'Tracing…' : !flow.steps.length ?
      'No indexed calls in this direction.' :
      <div style={{ maxHeight: 300, overflowY: 'auto' }}>
        {flow.steps.map((step, index) => <article key={index} style={{ marginBottom: 12 }}>
          <strong>{step.names.join(' → ')}</strong>
          <div className="muted">{({ IMPLEMENTS: 'Endpoint handler', HTTP_CALLS: 'HTTP request', INSTANTIATES: 'Constructor' } as Record<string, string>)[step.relation] || 'Call'} · {step.status}</div>
          {step.evidence_ids.slice(0, 3).map(id => {
            const loc = flow.evidence[id]?.locator;
            return loc?.path && <div key={id}><code>{loc.repository}/{loc.path}:{loc.line_start}</code></div>;
          })}
          {step.evidence_ids.length > 3 && <small>Showing 3 of {step.evidence_ids.length} references</small>}
        </article>)}
        {flow.truncated && 'Showing the first 100 links.'}
      </div>}
  </section>;
}
