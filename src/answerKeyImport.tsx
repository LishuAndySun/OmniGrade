import { Button } from '@radix-ui/themes';
import { Download, Upload } from 'lucide-react';
import { useRef, useState } from 'react';
import { api, kinds, message, type Exam, type Question } from './api';

type Problem = { line: number; message: string };
type AppliedRow = { line: number; number: string; question_id: string; created: boolean; answer: string };
type Preview = {
  questions: Question[];
  answers: Record<string, string>;
  created: string[];
  applied: AppliedRow[];
  problems: Problem[];
};

function describe(row: AppliedRow, question?: Question) {
  if (!question) return row.created ? 'Create' : 'Update';
  const kind = kinds[question.kind] ?? question.kind;
  const detail = question.kind === 'fill_blank'
    ? `${question.blanks} blank(s) · ${question.score} pt`
    : question.kind === 'single_choice' || question.kind === 'multiple_choice'
      ? `${question.options.join(', ')} · ${question.score} pt`
      : `${question.score} pt`;
  return `${row.created ? 'Create' : 'Update'} ${kind}: ${detail}`;
}

export function AnswerKeyImport({ exam, onApply }: { exam: Exam; onApply: (questions: Question[]) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [preview, setPreview] = useState<{ exam: Exam; result: Preview }>();
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const rows = preview?.result.applied ?? [];
  const byQuestion = new Map(preview?.result.questions.map(question => [question.id, question] as const));

  async function read(file: File) {
    setError('');
    setStatus('');
    setPreview(undefined);
    setPending(true);
    try {
      if (file.size > 128_000) throw new Error('CSV file must be 128 KB or smaller.');
      const csv = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      const result = await api<Preview>('/answer-keys/preview', 'POST', { exam, csv });
      setPreview({ exam, result });
      if (!result.applied.length) setError('No row in this CSV could be applied. See the report below.');
    } catch (failure) {
      setError(message(failure));
    } finally {
      setPending(false);
    }
  }

  async function downloadExample() {
    setError('');
    setStatus('');
    setDownloading(true);
    try {
      const { csv } = await api<{ csv: string }>('/answer-keys/example', 'POST', { exam });
      const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'answer-key.example.csv';
      anchor.click();
      URL.revokeObjectURL(url);
      setStatus('Downloaded the example CSV. Replace the sample answers with the real key.');
    } catch (failure) {
      setError(message(failure));
    } finally {
      setDownloading(false);
    }
  }

  const stale = preview && preview.exam !== exam;

  return <div className="answer-key-import">
    <p>{exam.questions.length} question(s) in this examination</p>
    <div className="actions">
      <input ref={input} type="file" accept=".csv,text/csv" hidden aria-label="Answer key CSV" onChange={event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (file) void read(file);
      }} />
      <Button type="button" variant="soft" disabled={pending} onClick={() => input.current?.click()}>
        <Upload size={15} /> {pending ? 'Checking CSV…' : 'Import answer key CSV'}
      </Button>
      <Button type="button" variant="outline" disabled={downloading} onClick={() => void downloadExample()}>
        <Download size={15} /> {downloading ? 'Preparing…' : 'Example CSV'}
      </Button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {status && <p role="status">{status}</p>}
    {preview && (stale ? <p role="status">Examination changed. Select the CSV again to refresh the preview.</p> :
      <div className="answer-key-editor">
        {preview.result.problems.length > 0 && <div role="alert">
          <p><strong>{preview.result.problems.length} row(s) could not be applied:</strong></p>
          <ul>{preview.result.problems.map(problem =>
            <li key={`${problem.line}-${problem.message}`}>Line {problem.line}: {problem.message}</li>)}</ul>
        </div>}
        {rows.length > 0 && <table aria-label="Answer key preview">
          <thead><tr><th scope="col">Question</th><th scope="col">Change</th><th scope="col">Answer</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.line}>
            <td>{row.number}</td><td>{describe(row, byQuestion.get(row.question_id))}</td><td>{row.answer || '—'}</td>
          </tr>)}</tbody>
        </table>}
        <div className="actions">
          <Button type="button" disabled={!rows.length} onClick={() => {
            const created = rows.filter(row => row.created).length;
            onApply(preview.result.questions);
            setStatus(`${created} question(s) created, ${rows.length - created} question(s) updated.`);
            setPreview(undefined);
          }}>Apply to draft</Button>
          <Button type="button" variant="outline" onClick={() => setPreview(undefined)}>Cancel</Button>
        </div>
      </div>)}
  </div>;
}
