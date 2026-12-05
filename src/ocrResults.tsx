import { Button } from '@radix-ui/themes';
import { useState } from 'react';
import { api, message, type OcrRun } from './api';

const statusLabels = {
  pending: 'Pending / incomplete',
  recognized: 'Recognized',
  validated: 'Validated',
  needs_review: 'Needs review',
};

function RunResult({ run }: { run: OcrRun }) {
  return <div>
    <p>{statusLabels[run.result.ocr_status]} · {run.result.attempts.length} attempt(s)</p>
    {run.result.recognized_text ? <p style={{ whiteSpace: 'pre-wrap' }}>{run.result.recognized_text}</p> :
      <p className="muted">No recognized text. Review the original answer images.</p>}
    {run.crops.length > 1 || (!run.result.recognized_text && run.crops.length > 0) ?
      run.crops.map(crop => <div key={crop.image_reference}>
        <strong>Region {crop.blank_index}{crop.page !== null ? ` · Page ${crop.page}` : ''}</strong>
        <p style={{ whiteSpace: 'pre-wrap' }}>{crop.recognition.recognized_text}</p>
      </div>) : null}
    {run.result.confidence !== null && <p>Confidence {Math.round(run.result.confidence * 100)}%</p>}
    {run.result.ocr_status === 'needs_review' && <p className="error">Human review required. Automatic grading is blocked.</p>}
    {run.result.attempts.map((attempt, index) => <div key={attempt.id ?? index}>
      {attempt.error && <p className="error">Attempt {index + 1} · {attempt.error}</p>}
      {attempt.semantic_validation && <details>
        <summary>Attempt {index + 1} · Jev {attempt.semantic_validation.verdict ?? 'unavailable'}</summary>
        {attempt.recognition && <p style={{ whiteSpace: 'pre-wrap' }}>{attempt.recognition.recognized_text}</p>}
        {attempt.semantic_validation.reason && <p>{attempt.semantic_validation.reason}</p>}
        {attempt.semantic_validation.error_code && <p className="error">Jev error: {attempt.semantic_validation.error_code}</p>}
        {attempt.semantic_validation.confidence !== null && <p>Jev confidence {Math.round(attempt.semantic_validation.confidence * 100)}%</p>}
        {attempt.semantic_validation.anomalies.map((anomaly, anomalyIndex) => <p key={anomalyIndex}>{anomaly}</p>)}
        {attempt.semantic_validation.issues.map((issue, issueIndex) => <p className="error" key={issueIndex}>{issue}</p>)}
        <small>{attempt.semantic_validation.requested_at} — {attempt.semantic_validation.responded_at}</small>
      </details>}
    </div>)}
  </div>;
}

export function OcrResults({ scanId, questionId, number, disabled, runs, loading, historyError, onRecognize, refreshHistory }: {
  scanId: string; questionId: string; number: string; disabled: boolean;
  runs: OcrRun[]; loading: boolean; historyError?: string;
  onRecognize: (action: () => Promise<void>) => void;
  refreshHistory: () => Promise<boolean>;
}) {
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const path = `/scans/${encodeURIComponent(scanId)}/ocr`;

  async function recognize() {
    setRunning(true);
    setError('');
    try {
      await api<OcrRun>(`${path}/${encodeURIComponent(questionId)}`, 'POST');
    } catch (reason) {
      setError(message(reason));
    } finally {
      await refreshHistory();
      setRunning(false);
    }
  }

  return <section aria-label={`OCR for question ${number}`}>
    <div className="section-heading"><strong>OCR text</strong>
      <Button disabled={disabled || loading || running} onClick={() => onRecognize(recognize)}>
        {running ? 'Recognizing…' : runs.length ? 'Reprocess OCR' : 'Run OCR'}
      </Button>
    </div>
    {loading && <p role="status">Loading OCR history…</p>}
    {running && <p role="status">Recognizing answer regions and validating OCR with Jev. Model initialization may take a moment.</p>}
    {(error || historyError) && <div>
      {error && <p role="alert" className="error">{error}</p>}
      {historyError && <p role="alert" className="error">{historyError}</p>}
      <Button disabled={disabled || running || loading} onClick={() => {
        setError('');
        void refreshHistory();
      }}>Reload OCR history</Button>
    </div>}
    {!loading && !error && !historyError && !runs.length && <p className="muted">OCR has not been run. Select Run OCR to recognize these answer regions.</p>}
    {runs[0] && <RunResult run={runs[0]} />}
    {runs.length > 1 && <details><summary>Previous OCR runs ({runs.length - 1})</summary>
      {runs.slice(1).map(run => <div key={run.id}><small>{run.created_at}</small><RunResult run={run} /></div>)}
    </details>}
  </section>;
}
