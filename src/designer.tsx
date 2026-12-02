import { Button } from '@radix-ui/themes';
import { ChevronLeft, ChevronRight, Download, Eye, MousePointer2, Plus, RotateCcw, Save } from 'lucide-react';
import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { api, kinds, message, newQuestion, request, type Candidate, type CandidateQRMode, type Element, type ExportFormat, type Kind, type Metadata, type Page, type Placement, type Project, type Template } from './api';
import { Field, IconButton } from './main';

export function TemplateControls({ template, change }: { template: Template; change: (next: Template) => void }) {
  const patch = (values: Partial<Template>) => change({ ...template, ...values });
  const numeric = (key: 'margin_mm' | 'gap_mm' | 'spacing_mm' | 'minimum_pages', label: string, min: number, max: number) =>
    <Field label={label}><input type="number" min={min} max={max} step={key === 'minimum_pages' ? 1 : 'any'}
      value={template[key]} onChange={event => patch({ [key]: event.target.valueAsNumber })} /></Field>;
  return <>
    <Field label="Template name"><input maxLength={120} value={template.name} onChange={event => patch({ name: event.target.value })} /></Field>
    <Field label="Paper"><select value={template.orientation} onChange={event => patch({ orientation: event.target.value as Template['orientation'] })}>
      <option value="portrait">A4 portrait</option><option value="landscape">A4 landscape</option>
    </select></Field>
    <div className="pair">
      <Field label="Columns"><select value={template.columns} onChange={event => patch({ columns: +event.target.value })}>
        <option value="1">1</option><option value="2">2</option><option value="3">3</option>
      </select></Field>
      <Field label="Alignment"><select value={template.align} onChange={event => patch({ align: event.target.value as Template['align'] })}>
        <option value="left">Left</option><option value="center">Center</option><option value="right">Right</option>
      </select></Field>
      {numeric('margin_mm', 'Margins (mm)', 12, 32)}{numeric('gap_mm', 'Column gap (mm)', 2, 10)}
      {numeric('spacing_mm', 'Block spacing (mm)', 1, 10)}{numeric('minimum_pages', 'Minimum pages', 1, 200)}
    </div>
    <Field label="Header"><input maxLength={120} value={template.header} onChange={event => patch({ header: event.target.value })} /></Field>
    <Field label="Footer"><input maxLength={120} value={template.footer} onChange={event => patch({ footer: event.target.value })} /></Field>
    <Field label="Page numbers"><input type="checkbox" checked={template.numbering} onChange={event => patch({ numbering: event.target.checked })} /></Field>
  </>;
}

type Rendered = { project: Project; spec: Page; total: number; url: string };
type Drag = { id: string; box: Placement; x: number; y: number; width: number; height: number; resize: boolean; bounds: Page['content_bounds'] };
const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));
const percent = (value: number) => `${value * 100}%`;

function placementOf(element: Element): Placement {
  const { x, y, width, height, page } = element;
  return { x, y, width, height, page };
}

export function Designer({ project, templates, change, refresh }: {
  project: Project; templates: Template[];
  change: (project: Project | ((current: Project) => Project)) => void; refresh: () => Promise<void>;
}) {
  const [page, setPage] = useState(1);
  const [mode, setMode] = useState<'edit' | 'preview'>('edit');
  const [rendered, setRendered] = useState<Rendered>();
  const [selected, select] = useState('');
  const [draft, setDraft] = useState<Placement>();
  const [ghost, setGhost] = useState<Placement>();
  const [kind, setKind] = useState<Kind>('single_choice');
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [rosterNotice, setRosterNotice] = useState('');
  const [studentId, setStudentId] = useState('');
  const [studentName, setStudentName] = useState('');
  const [candidateError, setCandidateError] = useState('');
  const [busy, setBusy] = useState(false);
  const sheet = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | undefined>(undefined);
  const template = project.template;
  const qrMode = project.exam.candidate_qr_mode ?? 'none';
  const candidates = project.exam.candidates ?? [];
  const canExportSheets = qrMode !== 'preprinted' || candidates.length > 0;
  const current = rendered?.project === project && rendered.spec.page === page && !loadError;

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const metadata = await api<Metadata>('/layout', 'POST', project, controller.signal);
        const index = Math.min(page, metadata.pages.length);
        if (index !== page) { setPage(index); return; }
        const response = await request(`/preview?page=${page}`, 'POST', project, controller.signal);
        const blob = await response.blob();
        if (controller.signal.aborted) return;
        setRendered({ project, spec: metadata.pages[index - 1], total: metadata.pages.length, url: URL.createObjectURL(blob) });
        setLoadError('');
      } catch (failure) {
        if (!controller.signal.aborted) setLoadError(message(failure));
      }
    }, 250);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [project, page]);

  useEffect(() => () => { if (rendered) URL.revokeObjectURL(rendered.url); }, [rendered]);

  function setTemplate(next: Template) {
    setLoadError('');
    change({ ...project, template: next });
  }

  function apply(id: string, box: Placement) {
    setDraft(box);
    setTemplate({ ...template, placements: { ...template.placements, [id]: box } });
    if (Number.isInteger(box.page) && box.page >= 1 && box.page <= 200) setPage(box.page);
  }

  function reset(id: string) {
    const placements = { ...template.placements };
    delete placements[id];
    setDraft(undefined);
    setTemplate({ ...template, placements });
  }

  async function perform(action: () => Promise<void>) {
    setBusy(true); setActionError(''); setNotice('');
    try { await action(); } catch (failure) { setActionError(message(failure)); } finally { setBusy(false); }
  }

  function addCandidate() {
    setRosterNotice('');
    setCandidateError('');
    const external_id = studentId.trim();
    const display_name = studentName.trim();
    if ([external_id, display_name].some(value => !value || [...value].length > 64 || /[\p{C}\p{Zl}\p{Zp}]/u.test(value))) {
      setCandidateError('Student ID and name must contain 1–64 printable characters.');
      return;
    }
    if (candidates.some(candidate => candidate.external_id === external_id)) {
      setCandidateError('This student ID is already in the roster.');
      return;
    }
    if (candidates.length >= 500) {
      setCandidateError('An examination may have at most 500 candidates.');
      return;
    }
    const candidate = { id: crypto.randomUUID().replaceAll('-', ''), external_id, display_name };
    change({ ...project, exam: { ...project.exam, candidates: [...candidates, candidate] } });
    setStudentId('');
    setStudentName('');
    setRosterNotice(`Added ${display_name} (${external_id}). Save the examination before scanning.`);
  }

  async function download(format: ExportFormat | 'qr-labels') {
    const response = await request(`/export/${format}`, 'POST', project);
    saveDownload(await response.blob(), format === 'qr-labels' ? 'candidate-qr-labels.pdf'
      : `answer-sheet.${format === 'json' ? 'layout.json' : format}`);
  }

  function saveDownload(blob: Blob, filename: string) {
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function begin(event: PointerEvent<HTMLDivElement>, element: Element) {
    if (!current || !rendered || !sheet.current || event.button !== 0) return;
    const dimensions = sheet.current.getBoundingClientRect();
    const box = placementOf(element);
    select(element.element_id);
    setDraft(box);
    drag.current = { id: element.element_id, box, x: event.clientX, y: event.clientY,
      width: dimensions.width, height: dimensions.height, bounds: rendered.spec.content_bounds,
      resize: (event.target as HTMLElement).classList.contains('handle') };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function position(event: PointerEvent<HTMLDivElement>, state: Drag): Placement {
    const { box, bounds } = state;
    const deltaX = (event.clientX - state.x) / state.width;
    const deltaY = (event.clientY - state.y) / state.height;
    return state.resize ? { ...box,
      width: clamp(box.width + deltaX, .07, bounds.x + bounds.width - box.x),
      height: clamp(box.height + deltaY, .02, bounds.y + bounds.height - box.y),
    } : { ...box,
      x: clamp(box.x + deltaX, bounds.x, bounds.x + bounds.width - box.width),
      y: clamp(box.y + deltaY, bounds.y, bounds.y + bounds.height - box.height),
    };
  }

  function finish(event: PointerEvent<HTMLDivElement>) {
    const state = drag.current;
    drag.current = undefined;
    setGhost(undefined);
    if (state && Math.hypot(event.clientX - state.x, event.clientY - state.y) > 2) apply(state.id, position(event, state));
  }

  const selectedBlock = rendered?.spec.elements.find(element => element.element_id === selected);
  const editable = draft ?? (selectedBlock && placementOf(selectedBlock));
  const total = rendered?.total ?? 1;
  return <>
    {loadError && <div className="error" role="alert">{loadError}</div>}
    {actionError && <div className="error" role="alert">{actionError}</div>}
    <div className="designer-grid">
      <aside className="inspector" aria-label="Layout settings">
        <section><h2>Page layout</h2><TemplateControls template={template} change={setTemplate} />
          <Button variant="soft" onClick={() => {
            const next = Math.min(200, Math.max(total, template.minimum_pages) + 1);
            setTemplate({ ...template, minimum_pages: next }); setPage(next);
          }} disabled={total >= 200}><Plus size={15} /> Add page</Button>
          {Object.keys(template.placements).length > 0 && <Button className="stack-button" variant="outline" onClick={() => {
            select(''); setDraft(undefined); setTemplate({ ...template, placements: {} });
          }}><RotateCcw size={15} /> Reset all blocks</Button>}
        </section>
        <section><h2>Candidate QR</h2>
          <Field label="Candidate QR mode"><select value={qrMode} disabled={busy} onChange={event => {
            const mode = event.target.value as CandidateQRMode;
            change({ ...project, exam: { ...project.exam, candidate_qr_mode: mode } });
          }}>
            <option value="none">Off</option><option value="preprinted">Preprint ID, name and QR</option>
            <option value="sticker">Paste a printed QR label</option>
          </select></Field>
          {qrMode !== 'none' && <>
            <form onSubmit={event => { event.preventDefault(); addCandidate(); }}>
              <Field label="Student ID"><input type="text" value={studentId} required maxLength={64} disabled={busy}
                onChange={event => { setStudentId(event.target.value); setCandidateError(''); }} /></Field>
              <Field label="Student Name"><input type="text" value={studentName} required maxLength={64} disabled={busy}
                onChange={event => { setStudentName(event.target.value); setCandidateError(''); }} /></Field>
              <Button type="submit" variant="soft" disabled={busy || !studentId.trim() || !studentName.trim()}><Plus size={15} /> Add candidate</Button>
              {candidateError && <p role="alert" className="error">{candidateError}</p>}
            </form>
            <Field label="Replace candidate roster (CSV)"><input type="file" accept=".csv,text/csv" disabled={busy}
              onChange={event => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = '';
                if (file) void perform(async () => {
                  setRosterNotice('');
                  const roster = await api<Candidate[]>('/candidates/import', 'POST', { csv: await file.text(), candidates });
                  change(current => current.exam.id === project.exam.id
                    ? { ...current, exam: { ...current.exam, candidates: roster } } : current);
                  setRosterNotice('Roster imported');
                });
              }} /></Field>
            <Button variant="ghost" onClick={() => saveDownload(new Blob(['ID,Name\n001,Example Student\n'], { type: 'text/csv' }), 'candidate-roster.example.csv')}>Example CSV</Button>
            <p className="muted">{candidates.length} candidates{qrMode === 'preprinted' && candidates.length > 0
              ? ` · Preview: ${candidates[0].display_name}` : ''}</p>
            {qrMode === 'sticker' && <Button variant="soft" disabled={!candidates.length || busy}
              onClick={() => void perform(() => download('qr-labels'))}><Download size={15} /> QR labels PDF</Button>}
          </>}
          {qrMode !== 'none' && rosterNotice && <p role="status">{rosterNotice}</p>}
        </section>
        <section><h2>Template library</h2>
          <Field label="Apply template"><select value="" onChange={event => {
            const saved = templates.find(item => item.id === event.target.value);
            if (!saved) return;
            select(''); setDraft(undefined);
            const valid = new Set([...project.exam.questions.map(item => `question:${item.id}`),
              ...project.exam.sections.map(item => `section:${item.id}`), ...project.exam.fields.map(item => `field:${item.id}`)]);
            setTemplate({ ...saved, placements: Object.fromEntries(Object.entries(saved.placements).filter(([key]) => valid.has(key))) });
          }}><option value="">Choose saved template</option>{templates.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></Field>
          <Button variant="soft" disabled={busy} onClick={() => void perform(async () => {
            const saved = await api<Template>('/templates', 'POST', template);
            setTemplate(saved); await refresh(); setNotice('Template saved to library');
          })}><Save size={15} /> Save to library</Button>
          {notice && <p role="status">{notice}</p>}
        </section>
      </aside>
      <div className="design-center">
        <div className="canvas-toolbar">
          <div className="segmented" aria-label="Designer mode">
            <button type="button" aria-pressed={mode === 'edit'} onClick={() => setMode('edit')}><MousePointer2 size={15} /> Edit</button>
            <button type="button" aria-pressed={mode === 'preview'} onClick={() => setMode('preview')}><Eye size={16} /> Preview</button>
          </div>
          <div className="actions pagination">
            <IconButton label="Previous page" onClick={() => setPage(page - 1)} disabled={page <= 1}><ChevronLeft size={16} /></IconButton>
            <span className="mono">{rendered?.spec.page ?? page} / {total}</span>
            <IconButton label="Next page" onClick={() => setPage(page + 1)} disabled={page >= total}><ChevronRight size={16} /></IconButton>
          </div>
        </div>
        <div className="canvas-area" aria-busy={!current && !loadError}>
          {rendered ? <div className="sheet" ref={sheet} style={{ aspectRatio: `${rendered.spec.width_mm} / ${rendered.spec.height_mm}` }}>
            <img src={rendered.url} alt={`Answer sheet, page ${rendered.spec.page}`} />
            {mode === 'edit' && rendered.spec.elements.map(element => {
              const box = element.element_id === selected && ghost ? ghost : element;
              return <div key={element.element_id} className={`block-overlay ${element.element_id === selected ? 'selected' : ''}`}
                role="button" tabIndex={current ? 0 : -1} aria-label={`Select ${element.label}`} title={element.label}
                style={{ left: percent(box.x), top: percent(box.y), width: percent(box.width), height: percent(box.height) }}
                onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault(); select(element.element_id); setDraft(placementOf(element));
                } }} onPointerDown={event => begin(event, element)} onPointerMove={event => {
                  if (drag.current) setGhost(position(event, drag.current));
                }} onPointerUp={finish} onPointerCancel={() => { drag.current = undefined; setGhost(undefined); }}>
                {element.element_id === selected && <span className="handle" title="Resize block" />}
              </div>;
            })}
          </div> : <p className="muted">{loadError ? 'Preview unavailable' : 'Rendering answer sheet…'}</p>}
        </div>
        <div className="canvas-footer"><span className="mono">A4 · {template.orientation}</span><div className="actions">
          <Button variant="soft" disabled={!current || busy} onClick={() => void perform(() => download('json'))}>JSON</Button>
          <Button variant="soft" disabled={!current || busy || !canExportSheets} onClick={() => void perform(() => download('pdf'))}><Download size={15} /> PDF</Button>
          <Button disabled={!current || busy || !canExportSheets} onClick={() => void perform(() => download('zip'))}>PDF + JSON</Button>
        </div></div>
      </div>
      {mode === 'edit' && <aside className="inspector blocks" aria-label="Block settings">
        <section><h2>Add blocks</h2>
          <Field label="Block type"><select value={kind} onChange={event => setKind(event.target.value as Kind)}>
            {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
          <Button variant="soft" onClick={() => change({ ...project, exam: { ...project.exam,
            questions: [...project.exam.questions, newQuestion(kind)] } })}><Plus size={15} /> Question block</Button>
          <Button className="stack-button" variant="soft" onClick={() => change({ ...project, exam: { ...project.exam,
            fields: [...project.exam.fields, { id: crypto.randomUUID(), label: 'Custom field' }] } })}><Plus size={15} /> Student field</Button>
          <Button className="stack-button" variant="soft" onClick={() => {
            const group = { id: crypto.randomUUID(), label: 'New group' };
            change({ ...project, exam: { ...project.exam, sections: [...project.exam.sections, group],
              questions: [...project.exam.questions, { ...newQuestion(kind), section_id: group.id }] } });
          }}><Plus size={15} /> Question group</Button>
        </section>
        <section><h2>Block placement</h2>
          <Field label="Page block"><select value={selectedBlock?.element_id ?? ''} onChange={event => {
            const chosen = rendered?.spec.elements.find(element => element.element_id === event.target.value);
            select(chosen?.element_id ?? ''); setDraft(chosen && placementOf(chosen));
          }}><option value="">Select a block</option>{rendered?.spec.elements.map(element =>
            <option key={element.element_id} value={element.element_id}>{element.label}</option>)}</select></Field>
          {selected && editable && <form onSubmit={event => { event.preventDefault(); apply(selected, editable); }}>
            <Field label="Target page"><input type="number" min="1" max="200" required value={editable.page}
              onChange={event => setDraft({ ...editable, page: event.target.valueAsNumber })} /></Field>
            <div className="pair">{(['x', 'y', 'width', 'height'] as const).map((key, index) => <Field key={key}
              label={['Left (%)', 'Top (%)', 'Width (%)', 'Height (%)'][index]}>
              <input type="number" min={index < 2 ? 0 : .01} max="100" step="any" required
                value={Number.isFinite(editable[key]) ? Number((editable[key] * 100).toFixed(5)) : ''}
                onChange={event => setDraft({ ...editable, [key]: event.target.valueAsNumber / 100 })} />
            </Field>)}</div>
            <div className="actions"><Button type="submit">Apply</Button>
              <IconButton label="Reset block to automatic layout" disabled={!template.placements[selected]} onClick={() => reset(selected)}><RotateCcw size={15} /></IconButton></div>
          </form>}
        </section>
      </aside>}
    </div>
  </>;
}