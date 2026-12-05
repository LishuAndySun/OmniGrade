import { expect, test } from '@playwright/test';
import type { AutoGradeRecord, OcrRun, Project, ScanSession } from '../../src/api';

function ocrRun(scanId: string, questionId: string, text: string, timestamp: string, validated = true): OcrRun {
  return {
    id: `${questionId}-${timestamp}`, scan_id: scanId, created_at: timestamp, completed_at: timestamp,
    result: {
      question_id: questionId, ocr_status: validated ? 'validated' : 'needs_review', recognized_text: text,
      image_reference: [], confidence: null, auto_grading_allowed: validated, needs_human_review: !validated,
      grading_status: validated ? 'ready' : 'blocked', attempts: [],
    },
    crops: [], attempt_crops: [],
  };
}

test('retries failed Haiku grading and prefills an editable score for confirmation', async ({ page }) => {
  const response = await page.request.post('/api/exams?sample=true');
  expect(response.ok()).toBeTruthy();
  const project: Project = await response.json();
  const question = project.exam.questions[0];
  const failed: AutoGradeRecord = {
    id: 'failed-grade', question_id: question.id, method: 'ai', status: 'needs_review', score: null,
    max_score: question.score, original_text: 'AI', reasoning: 'Haiku grading failed; manual review is required.',
    verdict: '', rubric_breakdown: [], confidence: null, model: null, source_version: null,
    created_at: new Date().toISOString(), error: 'invalid_response',
  };
  let scan: ScanSession = {
    id: 'retry-scan', examination_id: project.exam.id, original_filename: 'retry.pdf', status: 'review',
    pages: [], answers: [], subjective_crops: { [question.id]: ['crops/answer.png'] },
    manual_scores: {}, manual_grades: {}, auto_grade_history: [failed], grade_history: [], errors: [],
    total_score: 0, updated_at: '',
    candidate: { candidate_id: null, external_id: null, display_name: '', source: 'unknown', status: 'unconfirmed', reviewed_by: null },
  };
  let retries = 0;
  await page.route('**/api/exams', route => route.fulfill({ json: [project] }));
  await page.route('**/api/scans', route => route.fulfill({ json: [scan] }));
  await page.route('**/api/scans/retry-scan', route => route.fulfill({ json: scan }));
  await page.route('**/api/scans/retry-scan/grades/automatic', route => route.fulfill({ json: scan.auto_grade_history }));
  const started = '2025-01-01T00:00:00Z';
  let runs = [ocrRun(scan.id, question.id, 'AI', started)];
  let batchRequests = 0;
  let gradeWrites = 0;
  await page.route('**/api/scans/retry-scan/ocr', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: runs });
    expect(route.request().method()).toBe('POST');
    batchRequests += 1;
    if (batchRequests === 1) {
      runs = [ocrRun(scan.id, question.id, 'Unreadable', '2025-01-01T00:00:01Z', false), ...runs];
      return route.fulfill({ status: 422, json: { detail: 'Another crop was unavailable' } });
    }
    const timestamp = '2025-01-01T00:00:02Z';
    runs = [ocrRun(scan.id, question.id, 'AI', timestamp), ...runs];
    scan.auto_grade_history!.push({
      ...failed, id: `batch-grade-${batchRequests}`, score: 0, status: 'complete', error: null,
      reasoning: 'Does not match the rubric.', created_at: timestamp,
    });
    return route.fulfill({ status: 201, json: [runs[0]] });
  });
  await page.route(`**/api/scans/retry-scan/grades/${question.id}`, route => {
    expect(route.request().method()).toBe('PUT');
    gradeWrites += 1;
    const grade = route.request().postDataJSON();
    expect(grade.score).toBe(1);
    scan = { ...scan, manual_grades: { [question.id]: { ...grade, revision: 1 } }, total_score: grade.score };
    return route.fulfill({ json: scan });
  });
  await page.route(`**/api/scans/retry-scan/grades/automatic/${question.id}`, route => {
    expect(route.request().method()).toBe('POST');
    retries += 1;
    const completed: AutoGradeRecord = {
      ...failed, id: 'completed-grade', status: 'complete', score: question.score,
      reasoning: 'Matches the rubric.', verdict: 'correct', error: null, model: 'mock-haiku', confidence: 0,
      rubric_breakdown: [{ criterion: 'Answer matches', score: question.score }],
    };
    scan = { ...scan, auto_grade_history: [failed, completed] };
    return route.fulfill({ status: 201, json: completed });
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Scans & grading' }).click();
  await page.getByRole('button', { name: /retry\.pdf/ }).click();
  const panel = page.locator('.auto-grade-result');
  await expect(panel.getByText('Haiku error: invalid_response')).toBeVisible();
  await expect(panel).not.toContainText('confidence n/a');
  await expect(panel).not.toContainText('unversioned rubric');
  await panel.getByRole('button', { name: 'Retry Haiku grading' }).click();
  await expect(panel).toContainText(`Automatic grade: ${question.score} / ${question.score} · complete`);
  await expect(panel).toContainText('Answer matches');
  await expect(panel).toContainText('mock-haiku · confidence 0');
  await expect(panel.getByRole('button', { name: 'Retry Haiku grading' })).toBeDisabled();
  expect(retries).toBe(1);
  const score = page.getByLabel(/^Score for question /);
  const mark = page.getByRole('button', { name: 'OCR & Mark', exact: true });
  await expect(score).toHaveValue(String(question.score));
  await mark.click();
  await expect(page.getByText('Another crop was unavailable')).toBeVisible();
  await expect(page.getByText('Human review required. Automatic grading is blocked.')).toBeVisible();
  await expect(score).toHaveValue('');
  expect(batchRequests).toBe(1);

  await mark.click();
  await expect(score).toHaveValue('0');
  expect(gradeWrites).toBe(0);
  await score.fill('');
  await mark.click();
  await expect(mark).toBeEnabled();
  await expect(score).toHaveValue('');
  await score.fill('1');
  await page.getByRole('button', { name: 'Save grading' }).click();
  await expect(page.getByText('Total 1 pts')).toBeVisible();
  expect(gradeWrites).toBe(1);
  await mark.click();
  await expect(mark).toBeEnabled();
  await expect(score).toHaveValue('1');
  expect(batchRequests).toBe(4);
  expect(gradeWrites).toBe(1);
});

test('collapses finished examinations and lets users reopen them', async ({ page }) => {
  const response = await page.request.post('/api/exams?sample=true');
  expect(response.ok()).toBeTruthy();
  const sample: Project = await response.json();
  const draft = { ...sample, exam: { ...sample.exam, id: 'draft-exam', name: 'Draft exam', status: 'draft' } };
  const ready = { ...sample, exam: { ...sample.exam, id: 'ready-exam', name: 'Ready exam', status: 'ready' } };
  const finished = { ...sample, exam: { ...sample.exam, name: 'Finished exam', status: 'finished' } };
  await page.route('**/api/exams', route => route.fulfill({ json: [finished, draft, ready] }));
  await page.route(`**/api/exams/${finished.exam.id}`, route => route.fulfill({ json: finished }));
  await page.goto('/');

  const group = page.getByText('Finished examinations (1)', { exact: true });
  const finishedExam = page.getByRole('button', { name: /^Finished exam \d+ questions/ });
  await expect(page.getByRole('button', { name: /^Draft exam / })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Ready exam / })).toBeVisible();
  await expect(group).toBeVisible();
  await expect(finishedExam).toBeHidden();
  await group.click();
  await expect(finishedExam).toBeVisible();
  await group.click();
  await expect(finishedExam).toBeHidden();
  await group.click();
  await finishedExam.click();
  await expect(page.getByRole('heading', { name: 'Finished exam', exact: true })).toBeVisible();
});

test('shows only scans for the selected examination', async ({ page }) => {
  const projects: Project[] = [];
  for (const name of ['Scan exam A', 'Scan exam B', 'Scan exam without files']) {
    const response = await page.request.post('/api/exams');
    expect(response.ok()).toBeTruthy();
    const project: Project = await response.json();
    project.exam.name = name;
    projects.push(project);
  }
  const scans = projects.slice(0, 2).map((project, index): ScanSession => ({
    id: `scan-${index}`, examination_id: project.exam.id, original_filename: `answers-${index}.pdf`,
    status: 'complete', pages: [], answers: [], subjective_crops: {}, manual_scores: {}, manual_grades: {},
    grade_history: [], errors: [], total_score: 0, updated_at: '',
    candidate: { candidate_id: null, external_id: null, display_name: '', source: 'unknown', status: 'unconfirmed', reviewed_by: null },
  }));
  await page.route('**/api/exams', route => route.fulfill({ json: projects }));
  await page.route('**/api/scans', route => route.fulfill({ json: scans }));
  for (const scan of scans) {
    await page.route(`**/api/scans/${scan.id}`, route => route.fulfill({ json: scan }));
  }

  await page.goto('/');
  await page.getByRole('button', { name: 'Scans & grading' }).click();
  const exam = page.getByRole('combobox', { name: 'Examination', exact: true });
  const scanA = page.getByRole('button', { name: /answers-0\.pdf/ });
  const scanB = page.getByRole('button', { name: /answers-1\.pdf/ });
  await expect(exam).toHaveValue(projects[0].exam.id);
  await expect(scanB).toHaveCount(0);
  await scanA.click();
  await expect(page.getByRole('heading', { name: 'answers-0.pdf' })).toBeVisible();

  await exam.selectOption(projects[1].exam.id);
  await expect(scanA).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'answers-0.pdf' })).toHaveCount(0);
  await scanB.click();
  await expect(page.getByRole('heading', { name: 'answers-1.pdf' })).toBeVisible();

  await exam.selectOption(projects[2].exam.id);
  await expect(scanB).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Manual grading' })).toHaveCount(0);
  await expect(page.getByText('No scans imported for this examination.')).toBeVisible();
});

test('adds a student from Candidate QR and exports a printable label', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New examination' }).click();
  await page.getByRole('button', { name: 'Answer sheet designer' }).click();
  const mode = page.getByLabel('Candidate QR mode');
  await mode.selectOption('sticker');
  const id = page.getByLabel('Student ID', { exact: true });
  const name = page.getByLabel('Student Name', { exact: true });
  const add = page.getByRole('button', { name: 'Add candidate' });
  await expect(add).toBeDisabled();
  await id.fill(' 001 ');
  await name.fill(' 张三 ');
  await add.click();
  await expect(page.getByText('1 candidates', { exact: true })).toBeVisible();
  await id.fill('001');
  await name.fill('Duplicate');
  await add.click();
  await expect(page.getByText('This student ID is already in the roster.')).toBeVisible();

  const savedResponse = page.waitForResponse(response =>
    response.request().method() === 'PUT' && response.url().includes('/api/exams/'));
  await page.getByRole('button', { name: 'Save draft' }).click();
  const saved = await savedResponse;
  expect(saved.ok()).toBeTruthy();
  const project: Project = await saved.json();
  expect(project.exam.candidates).toEqual([{ id: expect.stringMatching(/^[0-9a-f]{32}$/), external_id: '001', display_name: '张三' }]);

  const downloadEvent = page.waitForEvent('download');
  await page.getByRole('button', { name: 'QR labels PDF' }).click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe('candidate-qr-labels.pdf');
  expect(await download.failure()).toBeNull();
});

test('reviews candidate identity from a QR match or handwritten fields', async ({ page }) => {
  const response = await page.request.post('/api/exams?sample=true');
  expect(response.ok()).toBeTruthy();
  const project: Project = await response.json();
  const question = project.exam.questions[0];
  const manualScan: ScanSession = {
    id: 'identity-manual', examination_id: project.exam.id, original_filename: 'handwritten.pdf', status: 'review',
    pages: [], answers: [], subjective_crops: { [question.id]: ['crops/answer.png'] }, manual_scores: {}, manual_grades: {},
    candidate_field_crops: [{ field_id: 'name', label: 'Name', page: 1, file_key: 'crops/candidate.png' }],
    candidate_qr_crops: [{ page: 1, file_key: 'crops/candidate-qr.png', decoded: false }],
    grade_history: [], errors: [], total_score: 0, updated_at: '',
    candidate: { candidate_id: null, external_id: null, display_name: '', source: 'unknown', status: 'unconfirmed', reviewed_by: null },
  };
  const qrScan: ScanSession = {
    ...manualScan, id: 'identity-qr', original_filename: 'qr.pdf',
    candidate: { candidate_id: 'roster-1', external_id: '001', display_name: 'QR Student', source: 'qr', status: 'confirmed', reviewed_by: null },
  };
  await page.route('**/api/exams', route => route.fulfill({ json: [project] }));
  await page.route('**/api/scans', route => route.fulfill({ json: [manualScan, qrScan] }));
  await page.route('**/api/scans/identity-manual', route => route.fulfill({ json: manualScan }));
  await page.route('**/api/scans/identity-manual/grades/automatic', route => route.fulfill({ json: [] }));
  await page.route('**/api/scans/identity-qr', route => route.fulfill({ json: qrScan }));
  let ocrRuns: OcrRun[] = [];
  let failRecognition = false;
  await page.route('**/api/scans/identity-qr/ocr**', route => route.fulfill({ json: [] }));
  await page.route('**/api/scans/identity-qr/grades/automatic', route => route.fulfill({ json: [] }));
  await page.route('**/api/scans/identity-manual/ocr**', route => {
    if (route.request().method() === 'POST') {
      if (failRecognition) return route.fulfill({ status: 503, json: { detail: 'OCR service unavailable' } });
      const recognition = { recognized_text: `Recognized answer ${ocrRuns.length + 1}`, confidence: null };
      const validated = ocrRuns.length === 0;
      const timestamp = new Date().toISOString();
      const run: OcrRun = {
        id: `run-${ocrRuns.length}`, scan_id: manualScan.id, created_at: timestamp, completed_at: timestamp,
        result: {
          question_id: question.id, ocr_status: validated ? 'validated' : 'needs_review',
          image_reference: ['crops/answer.png'], recognized_text: recognition.recognized_text, confidence: null,
          auto_grading_allowed: validated, needs_human_review: !validated, grading_status: validated ? 'ready' : 'blocked',
          attempts: [{
            engine: 'mock', preprocessing: 'original', recognition, error: null, validation: validated ? 'accepted' : null,
            semantic_validation: {
              status: validated ? 'passed' : 'unavailable', verdict: validated ? 'valid' : null,
              confidence: validated ? 0.96 : null, reason: validated ? 'Text is coherent.' : null,
              anomalies: [], issues: [], error_code: validated ? null : 'timeout',
              requested_at: timestamp, responded_at: timestamp,
            },
          }],
        },
        crops: [{ image_reference: 'crops/answer.png', page: 1, region_index: 1, blank_index: 1, recognition }], attempt_crops: [],
      };
      ocrRuns = [run, ...ocrRuns];
      return route.fulfill({ status: 201, json: run });
    }
    return route.fulfill({ json: ocrRuns });
  });
  await page.route('**/api/scans/identity-manual/candidate', route => {
    const candidate = route.request().postDataJSON();
    return route.fulfill({ json: { ...manualScan, candidate } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Scans & grading' }).click();
  await page.getByRole('button', { name: /qr\.pdf/ }).click();
  await expect(page.locator('.candidate-review').getByText('QR Student · 001', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Candidate ID')).toHaveCount(0);
  await page.getByRole('button', { name: 'Correct identity' }).click();
  await expect(page.getByLabel('Candidate ID')).toHaveValue('001');
  await expect(page.getByRole('button', { name: 'Confirm identity' })).toBeDisabled();

  await page.getByRole('button', { name: /handwritten\.pdf/ }).click();
  await expect(page.getByRole('img', { name: 'Name field on page 1' })).toHaveAttribute('src', /crops\/candidate\.png$/);
  await page.locator('.candidate-qr summary').click();
  await expect(page.getByRole('img', { name: 'Candidate QR area on page 1' }))
    .toHaveAttribute('src', /crops\/candidate-qr\.png$/);
  const score = page.getByLabel(/^Score for question /);
  await score.fill('1');
  await page.getByLabel('Candidate name').fill(' Handwritten Student ');
  await page.getByLabel('Candidate ID').fill(' 002 ');
  await page.getByRole('button', { name: 'Confirm identity' }).click();
  await expect(page.getByText('Identity confirmed manually.')).toBeVisible();
  await expect(page.getByLabel('Candidate ID')).toHaveValue('002');
  await expect(score).toHaveValue('1');

  const ocr = page.getByRole('region', { name: /^OCR for question / });
  const visibleTranscript = (text: string) => ocr.getByText(text, { exact: true }).filter({ visible: true });
  await ocr.getByRole('button', { name: 'Run OCR', exact: true }).click();
  await expect(visibleTranscript('Recognized answer 1')).toBeVisible();
  await expect(ocr.getByText('Validated · 1 attempt(s)', { exact: true })).toBeVisible();
  await expect(ocr.getByText('Attempt 1 · Jev valid', { exact: true })).toBeVisible();
  await expect(score).toHaveValue('1');
  await ocr.getByRole('button', { name: 'Reprocess OCR' }).click();
  await expect(visibleTranscript('Recognized answer 2')).toBeVisible();
  await expect(ocr.getByText('Human review required. Automatic grading is blocked.')).toBeVisible();
  await ocr.getByText('Attempt 1 · Jev unavailable', { exact: true }).click();
  await expect(ocr.getByText('Jev error: timeout', { exact: true })).toBeVisible();
  await ocr.getByText('Attempt 1 · Jev unavailable', { exact: true }).click();
  await expect(score).toHaveValue('1');
  await ocr.getByText('Previous OCR runs (1)', { exact: true }).click();
  await expect(visibleTranscript('Recognized answer 1')).toBeVisible();

  failRecognition = true;
  await ocr.getByRole('button', { name: 'Reprocess OCR' }).click();
  await expect(ocr.getByRole('alert')).toHaveText('OCR service unavailable');
  await expect(visibleTranscript('Recognized answer 2')).toBeVisible();
  await ocr.getByRole('button', { name: 'Reload OCR history' }).click();
  await expect(ocr.getByRole('alert')).toHaveCount(0);
  await expect(score).toHaveValue('1');

  await page.getByRole('button', { name: /qr\.pdf/ }).click();
  await expect(ocr.getByText(/Recognized answer/)).toHaveCount(0);
  await expect(ocr.getByRole('button', { name: 'Run OCR', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: /handwritten\.pdf/ }).click();
  await expect(visibleTranscript('Recognized answer 2')).toBeVisible();
});

test('clears all questions only after confirmation and saves the empty examination', async ({ page }) => {
  const created = await page.request.post('/api/exams?sample=true');
  expect(created.ok()).toBeTruthy();
  const project: Project = await created.json();
  project.exam.name = 'Clear questions exam';
  const fieldKey = `field:${project.exam.fields[0].id}`;
  const questionKey = `question:${project.exam.questions[0].id}`;
  const placement = { page: 1, x: 0.1, y: 0.3, width: 0.3, height: 0.1 };
  project.template.placements = { [fieldKey]: placement, [questionKey]: placement };
  const examUrl = `/api/exams/${project.exam.id}`;
  expect((await page.request.put(examUrl, { data: project })).ok()).toBeTruthy();

  await page.goto('/');
  await page.getByRole('button', { name: /^Clear questions exam \d+ questions/ }).click();
  const clear = page.getByRole('button', { name: 'Clear all questions' });
  const empty = page.getByText('No questions yet.');
  page.once('dialog', dialog => dialog.dismiss());
  await clear.click();
  await expect(empty).toBeHidden();

  let confirmationMessage = '';
  page.once('dialog', async dialog => {
    confirmationMessage = dialog.message();
    await dialog.accept();
  });
  await clear.click();
  expect(confirmationMessage).toContain(`${project.exam.questions.length} question(s) from “Clear questions exam”`);
  await expect(empty).toBeVisible();
  await expect(clear).toBeDisabled();
  await expect(page.getByText('Unsaved changes', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Save draft' }).click();
  await expect(page.getByText('Draft saved', { exact: true })).toBeVisible();

  const saved: Project = await (await page.request.get(examUrl)).json();
  expect(saved.exam).toEqual({ ...project.exam, questions: [] });
  expect(saved.template.placements).toEqual({ [fieldKey]: placement });
  await page.reload();
  await page.getByRole('button', { name: /^Clear questions exam 0 questions/ }).click();
  await expect(empty).toBeVisible();
});

test('imports objective questions from CSV into an empty examination', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New examination' }).click();
  await page.getByLabel('Examination name').fill('CSV import exam');
  await expect(page.getByRole('button', { name: 'Import answer key CSV' })).toBeEnabled();
  await page.getByLabel('Answer key CSV').setInputFiles({
    name: 'answer-key.csv', mimeType: 'text/csv', buffer: Buffer.from(
      'question,answer,kind,score,blanks,title\n1,B,single_choice,2,,Pick one\n2,A|C,multiple_choice,3,,Pick two\n'
      + '3,N,single_choice,2,,Yes or no\n4,,fill_blank,5,2,Fill both blanks\n5,A|B,fill_blank,5,2,Write both blanks\n'),
  });
  const preview = page.getByRole('table', { name: 'Answer key preview' });
  await expect(preview.getByRole('row', { name: /2 Create multiple choice/i })).toContainText('A|C');
  await expect(preview.getByRole('row', { name: /3 Create single choice/i })).toContainText('Y, N');
  await expect(preview.getByRole('row', { name: /4 Create fill in the blank/i })).toContainText('2 blank(s) · 5 pt');
  await expect(preview.getByRole('row', { name: /5 Create fill in the blank/i })).toContainText('A|B');
  await page.getByRole('button', { name: 'Apply to draft' }).click();
  await expect(page.getByLabel('Correct answer: B')).toBeChecked();

  await page.getByRole('button', { name: 'Save draft' }).click();
  await expect(page.getByText('Draft saved', { exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole('button', { name: /^CSV import exam 5 question/ }).click();
  await expect(page.getByLabel('Correct answer: B')).toBeChecked();
});

test('configures and persists a single-choice answer key', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New examination' }).click();
  await page.getByLabel('Examination name').fill('Single answer key exam');
  await page.getByRole('button', { name: 'Add question' }).click();
  await expect(page.getByRole('heading', { name: 'Answer Key', exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('Select a correct answer');
  await page.getByLabel('Correct answer: B').check();
  await expect(page.getByRole('region', { name: 'Answer Key' }).getByRole('status')).toContainText('Correct answer: B');
  await page.getByLabel('Correct answer: A').check();
  await page.getByLabel('Option 1', { exact: true }).fill('Alpha');
  await expect(page.getByLabel('Correct answer: Alpha')).toBeChecked();

  const saved = page.waitForResponse(response => response.request().method() === 'PUT' && /\/api\/exams\//.test(response.url()));
  await page.getByRole('button', { name: 'Save draft' }).click();
  const response = await saved;
  expect(response.ok()).toBeTruthy();
  const project: Project = await response.json();
  const question = project.exam.questions[0];
  expect(question.options).toContain('Alpha');
  expect(question.answer_key?.correct_option_id).toBe(question.option_ids?.[0]);
  const scoreUrl = `/api/exams/${project.exam.id}/questions/${question.id}/score`;
  expect((await (await page.request.post(scoreUrl, { data: { selected_options: [question.option_ids![0]] } })).json()).score).toBe(question.score);
  expect((await (await page.request.post(scoreUrl, { data: { selected_options: [question.option_ids![1]] } })).json()).score).toBe(0);
  expect((await (await page.request.post(scoreUrl, { data: { selected_options: [] } })).json()).score).toBe(0);

  await page.reload();
  await page.getByRole('button', { name: /^Single answer key exam 1 question/ }).click();
  await expect(page.getByLabel('Correct answer: Alpha')).toBeChecked();
  await page.getByLabel('Option count').selectOption('2');
  await expect(page.getByLabel('Correct answer: Alpha')).toBeChecked();
  await page.getByLabel('Question typeSingle').selectOption('multiple_choice');
  await expect(page.getByLabel('Custom multiple-choice scoring')).not.toBeChecked();
  await page.getByLabel('Question typeSingle').selectOption('single_choice');
  await expect(page.getByRole('alert')).toContainText('Select a correct answer');
});

test('configures and persists ordered AND scoring rules on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('button', { name: 'New examination' }).click();
  await page.getByLabel('Examination name').fill('Ordered scoring exam');
  await page.getByLabel('New question type').selectOption('multiple_choice');
  await page.getByRole('button', { name: 'Add question' }).click();
  await page.getByLabel('Maximum score').fill('3');
  await page.getByLabel('Custom multiple-choice scoring').check();
  await page.getByLabel('Correct option 2: B').check();
  await page.getByLabel('Correct option 3: C').check();
  await page.getByLabel('Option 3', { exact: true }).fill('C-alt');
  await expect(page.getByLabel('Correct option 3: C-alt')).toBeChecked();
  await page.getByLabel('Default score').fill('0.25');

  await page.getByRole('button', { name: 'Add rule' }).click();
  const secondRule = page.getByRole('group', { name: 'Rule 2', exact: true });
  await secondRule.getByLabel('Award points').fill('1.5');
  await secondRule.getByRole('button', { name: 'Add condition' }).click();
  await secondRule.getByLabel('Condition 2 variable').selectOption('incorrect_selected_count');
  await expect(secondRule.getByText('AND', { exact: true })).toBeVisible();
  await secondRule.getByRole('button', { name: 'Add condition' }).click();
  await secondRule.getByRole('button', { name: 'Remove condition 3' }).click();
  await page.getByRole('button', { name: 'Move rule 2 up' }).click();
  const firstRule = page.getByRole('group', { name: 'Rule 1', exact: true });
  await expect(firstRule.getByLabel('Award points')).toHaveValue('1.5');
  await page.getByRole('button', { name: 'Move rule 1 down' }).click();
  await expect(firstRule.getByLabel('Award points')).toHaveValue('3');
  await page.getByRole('button', { name: 'Add rule' }).click();
  await page.getByRole('button', { name: 'Remove rule 3' }).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);

  const saved = page.waitForResponse(response => response.request().method() === 'PUT' && /\/api\/exams\//.test(response.url()));
  await page.getByRole('button', { name: 'Save draft' }).click();
  const response = await saved;
  expect(response.ok()).toBeTruthy();
  const project: Project = await response.json();
  const scoreUrl = `/api/exams/${project.exam.id}/questions/${project.exam.questions[0].id}/score`;
  for (const [selected_options, score, matched_rule_index] of [
    [['A', 'B', 'C-alt'], 3, 0], [['B', 'A', 'A'], 1.5, 1], [['A', 'B', 'D'], 0.25, null],
  ] as const) {
    const result = await page.request.post(scoreUrl, { data: { selected_options } });
    expect(result.ok()).toBeTruthy();
    expect(await result.json()).toEqual({ score, matched_rule_index });
  }
  await page.reload();
  await page.getByRole('button', { name: /^Ordered scoring exam 1 question/ }).click();
  await page.getByRole('button', { name: /Multiple choice 3 pts/ }).click();
  await expect(page.getByLabel('Correct option 3: C-alt')).toBeChecked();
  await expect(page.getByLabel('Default score')).toHaveValue('0.25');
  await expect(firstRule.getByLabel('Condition 1 variable')).toHaveValue('is_exact_match');
  await expect(secondRule.getByLabel('Condition 2 variable')).toHaveValue('incorrect_selected_count');
});

test('applies scoring policy in bulk while preserving answers and handling incompatible scores', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New examination' }).click();
  await page.getByLabel('Examination name').fill('Bulk scoring exam');
  await page.getByLabel('New question type').selectOption('multiple_choice');
  await page.getByRole('button', { name: 'Add question' }).click();
  await page.getByLabel('Maximum score').fill('3');
  await page.getByLabel('Custom multiple-choice scoring').check();
  await page.getByLabel('Correct option 1: A').uncheck();
  await page.getByLabel('Correct option 2: B').check();
  await page.getByLabel('Default score').fill('0.5');
  await page.getByRole('button', { name: 'Add rule' }).click();
  await page.getByRole('group', { name: 'Rule 2' }).getByLabel('Award points').fill('3');
  await page.getByRole('group', { name: 'Rule 2' }).getByRole('button', { name: 'Add condition' }).click();
  await page.getByLabel('Condition 2 variable').selectOption('incorrect_selected_count');

  await page.getByRole('button', { name: 'Add group' }).click();
  await page.getByLabel('Question group 1').fill('Group A');
  await page.getByRole('button', { name: 'Add question' }).click();
  await page.locator('select').filter({ has: page.locator('option', { hasText: 'Group A' }) }).selectOption({ label: 'Group A' });
  await page.getByLabel('Maximum score').fill('3');
  await page.getByLabel('Custom multiple-choice scoring').check();
  await page.getByLabel('Correct option 1: A').check();
  await page.getByLabel('Default score').fill('0.25');
  await page.getByRole('button', { name: 'Add question' }).click();
  await page.locator('select').filter({ has: page.locator('option', { hasText: 'Group A' }) }).selectOption({ label: 'Group A' });
  await page.getByLabel('Maximum score').fill('2');

  await page.getByLabel('Select question 1 for bulk scoring').check();
  await page.getByLabel('Select question 2 for bulk scoring').check();
  await page.getByLabel('Select question 3 for bulk scoring').check();
  await page.getByRole('button', { name: 'Apply Scoring Policy to Selected Questions' }).click();
  await expect(page.getByText(/Incompatible: policy awards exceed maximum score/).first()).toBeVisible();
  await page.getByLabel('Existing policies').selectOption('replace');
  await page.getByRole('button', { name: 'Apply to 2 questions' }).click();
  await expect(page.locator('.bulk-result')).toContainText('Applied to 2 questions; skipped 0; failed 1');
  await page.getByRole('button', { name: 'Save draft' }).click();
  await page.reload();
  await page.getByRole('button', { name: /^Bulk scoring exam 3 questions/ }).click();
  await page.getByRole('button', { name: /Multiple choice 3 pts/ }).nth(0).click();
  await expect(page.getByLabel('Custom multiple-choice scoring')).toBeChecked();
  await expect(page.getByLabel('Correct option 2: B')).toBeChecked();
  await page.getByRole('button', { name: /Multiple choice 3 pts/ }).nth(1).click();
  await expect(page.getByLabel('Correct option 1: A')).toBeChecked();
  await expect(page.getByLabel('Default score')).toHaveValue('0.5');
  await expect(page.getByLabel('Condition 2 variable')).toHaveValue('incorrect_selected_count');
});

test('create, design, save, reopen and export an examination', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New examination' }).click();
  await page.getByLabel('Examination name').fill('Browser examination');
  await page.getByRole('button', { name: 'Add question' }).click();
  await page.getByLabel('Option count').selectOption('5');
  await page.getByLabel('Option 5').fill('Other');
  await page.getByLabel('New question type').selectOption('written');
  await page.getByRole('button', { name: 'Add question' }).click();
  await page.getByLabel('Title or instruction').fill('Show your calculations');
  await page.getByRole('button', { name: 'Move question up' }).click();
  await page.getByRole('button', { name: 'Answer sheet designer' }).click();
  await expect(page.getByRole('img', { name: 'Answer sheet, page 1' })).toBeVisible();
  await page.getByRole('button', { name: 'Select Student name', exact: true }).click();
  await page.getByLabel('Target page').fill('2');
  await page.getByLabel('Width (%)').fill('36');
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(page.getByRole('img', { name: 'Answer sheet, page 2' })).toBeVisible();
  const fieldBlock = page.getByRole('button', { name: 'Select Student name', exact: true });
  await expect(fieldBlock).toBeVisible();
  await fieldBlock.hover({ position: { x: 10, y: 10 } });
  const original = (await fieldBlock.boundingBox())!;
  await page.mouse.down();
  await page.mouse.move(original.x + 34, original.y + 34, { steps: 4 });
  await page.mouse.up();
  await expect(page.getByRole('button', { name: 'PDF + JSON', exact: true })).toBeEnabled();
  const moved = (await fieldBlock.boundingBox())!;
  expect(moved.x).toBeGreaterThan(original.x + 18);
  expect(moved.y).toBeGreaterThan(original.y + 18);
  const resize = fieldBlock.getByTitle('Resize block');
  await resize.hover();
  const handle = (await resize.boundingBox())!;
  await page.mouse.down();
  await page.mouse.move(handle.x + 26, handle.y + 18, { steps: 4 });
  await page.mouse.up();
  await expect(page.getByRole('button', { name: 'PDF + JSON', exact: true })).toBeEnabled();
  expect((await fieldBlock.boundingBox())!.width).toBeGreaterThan(moved.width + 15);
  await page.getByRole('button', { name: 'Save to library' }).click();
  await expect(page.getByText('Template saved to library')).toBeVisible();
  await page.getByRole('button', { name: 'Save draft' }).click();
  await expect(page.getByText('Draft saved')).toBeVisible();
  await page.getByRole('button', { name: 'Examinations', exact: true }).click();
  await page.getByRole('button', { name: /^Browser examination 2 questions/ }).click();
  await expect(page.getByLabel('Examination name')).toHaveValue('Browser examination');
  await page.getByRole('button', { name: 'Answer sheet designer' }).click();
  await page.getByRole('button', { name: 'Next page' }).click();
  await page.getByRole('button', { name: 'Preview', exact: true }).click();
  await expect(page.getByRole('img', { name: 'Answer sheet, page 2' })).toBeVisible();
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'PDF + JSON', exact: true }).click();
  expect((await downloadPromise).suggestedFilename()).toBe('answer-sheet.zip');
  if (process.env.OMNIGRADE_SCREENSHOTS) {
    await page.getByRole('button', { name: 'Previous page' }).click();
    await expect(page.getByRole('img', { name: 'Answer sheet, page 1' })).toBeVisible();
    await page.screenshot({ path: 'examples/designer-desktop.png' });
  }
});

test('renders the sample designer on a narrow mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('button', { name: 'Load example' }).click();
  await page.getByRole('button', { name: 'Answer sheet designer' }).click();
  const image = page.getByRole('img', { name: 'Answer sheet, page 1' });
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate(element => (element as HTMLImageElement).naturalWidth)).toBeGreaterThan(500);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  if (process.env.OMNIGRADE_SCREENSHOTS) {
    await page.screenshot({ path: 'examples/designer-mobile.png' });
  }
});