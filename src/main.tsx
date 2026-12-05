import { Button, Theme } from '@radix-ui/themes';
import { ArrowDown, ArrowUp, ClipboardList, Copy, FilePlus2, Files, KeyRound, LayoutTemplate, Plus, Save, ScanLine, Trash2, Upload } from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { api, comparisons, countVariables, flagVariables, kinds, message, newQuestion, type Condition, type Exam, type Kind, type Project, type Question, type ScoringPolicy, type ScoringRule, type ScanSession, type Template, type AutoGradeRecord, type OcrRun } from './api';
import { AnswerKeyImport } from './answerKeyImport';
import { OcrResults } from './ocrResults';
import { Designer, TemplateControls } from './designer';
import '@radix-ui/themes/styles.css';
import './style.css';

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>;
}

export function IconButton({ label, onClick, children, disabled }: {
  label: string; onClick: () => void; children: ReactNode; disabled?: boolean;
}) {
  return <Button type="button" variant="soft" color="gray" size="2" className="icon-btn" title={label}
    aria-label={label} onClick={onClick} disabled={disabled}>{children}</Button>;
}

function ScoringEditor({ question, change }: { question: Question; change: (policy: ScoringPolicy | null) => void }) {
  const scoring = question.scoring;
  function newCondition(): Condition {
    return { variable: 'correct_selected_count', operator: '>=', value: 1 };
  }
  function enable(enabled: boolean) {
    change(enabled ? {
      correct_options: [question.options[0]], default_score: 0,
      rules: [{ score: question.score, conditions: [{ variable: 'is_exact_match', operator: '==', value: true }] }],
    } : null);
  }
  function scoreField(label: string, value: number, update: (value: number) => void) {
    return <Field label={label}><input type="number" min="0" max={question.score} step="any" value={value}
      aria-invalid={value < 0 || value > question.score} onChange={event => update(+event.target.value)} /></Field>;
  }
  return <div className="scoring-editor">
    <Field label="Custom multiple-choice scoring"><input type="checkbox" checked={!!scoring}
      onChange={event => enable(event.target.checked)} /></Field>
    {scoring && <>
      <fieldset className="scoring-group"><legend>Correct options</legend>
        <div className="answer-key">{question.options.map((option, position) =>
          <Field label={`Correct option ${position + 1}: ${option}`} key={position}>
            <input type="checkbox" checked={scoring.correct_options.includes(option)} onChange={event => change({
              ...scoring,
              correct_options: event.target.checked ? [...scoring.correct_options, option] : scoring.correct_options.filter(item => item !== option),
            })} />
          </Field>)}
        </div>
        {!scoring.correct_options.length && <p role="alert">Select at least one correct option.</p>}
      </fieldset>
      {scoreField('Default score', scoring.default_score, default_score => change({ ...scoring, default_score }))}
      <h4>Rules in priority order</h4>
      {scoring.rules.map((rule, index) => {
        const number = index + 1;
        const updateRule = (updated: ScoringRule) => change({ ...scoring, rules: scoring.rules.map((item, position) => position === index ? updated : item) });
        function move(offset: number) {
          const rules = [...scoring!.rules];
          const target = index + offset;
          [rules[index], rules[target]] = [rules[target], rules[index]];
          change({ ...scoring!, rules });
        }
        return <fieldset key={index} className="scoring-group"><legend>Rule {number}</legend>
          <div className="section-heading">
            {scoreField('Award points', rule.score, score => updateRule({ ...rule, score }))}
            <div className="actions">
              <IconButton label={`Move rule ${number} up`} disabled={index === 0} onClick={() => move(-1)}><ArrowUp size={15} /></IconButton>
              <IconButton label={`Move rule ${number} down`} disabled={number === scoring.rules.length} onClick={() => move(1)}><ArrowDown size={15} /></IconButton>
              <IconButton label={`Remove rule ${number}`} onClick={() => change({ ...scoring, rules: scoring.rules.filter((_, position) => index !== position) })}><Trash2 size={15} /></IconButton>
            </div>
          </div>
          {rule.conditions.map((condition, position) => {
            const update = (updated: Condition) => updateRule({ ...rule, conditions: rule.conditions.map((item, current) => current === position ? updated : item) });
            return <div key={position} className="scoring-condition">
              <strong>{position === 0 ? 'IF' : 'AND'}</strong>
              <Field label={`Condition ${position + 1} variable`}><select value={condition.variable} onChange={event => {
                const variable = event.target.value as Condition['variable'];
                if (variable === 'is_exact_match' || variable === 'is_blank') update({ variable, operator: '==', value: true });
                else update({ variable, operator: '==', value: 0 });
              }}>
                {Object.entries({ ...countVariables, ...flagVariables }).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select></Field>
              <Field label="Operator"><select value={condition.operator} onChange={event => {
                if (condition.variable === 'is_exact_match' || condition.variable === 'is_blank') {
                  update({ ...condition, operator: event.target.value as '==' | '!=' });
                } else update({ ...condition, operator: event.target.value as typeof comparisons[number] } as Condition);
              }}>
                {(typeof condition.value === 'boolean' ? comparisons.slice(0, 2) : comparisons).map(operator => <option key={operator}>{operator}</option>)}
              </select></Field>
              <Field label="Value">{condition.variable === 'is_exact_match' || condition.variable === 'is_blank'
                ? <select value={String(condition.value)} onChange={event => update({ ...condition, value: event.target.value === 'true' })}>
                  <option value="true">True</option><option value="false">False</option>
                </select>
                : <input type="number" min="0" step="1" value={condition.value as number} onChange={event =>
                  update({ ...condition, value: +event.target.value } as Condition)} />}</Field>
              <IconButton label={`Remove condition ${position + 1}`} disabled={rule.conditions.length === 1} onClick={() =>
                updateRule({ ...rule, conditions: rule.conditions.filter((_, current) => current !== position) })}><Trash2 size={15} /></IconButton>
            </div>;
          })}
          <Button type="button" variant="soft" onClick={() => updateRule({ ...rule, conditions: [...rule.conditions, newCondition()] })}><Plus size={15} /> Add condition</Button>
        </fieldset>;
      })}
      <Button type="button" variant="soft" onClick={() => change({ ...scoring, rules: [...scoring.rules, { score: 0, conditions: [newCondition()] }] })}><Plus size={15} /> Add rule</Button>
    </>}
  </div>;
}

function ExamEditor({ exam, change, onClearQuestions }: {
  exam: Exam; change: (exam: Exam) => void; onClearQuestions: () => void;
}) {
  const [selected, select] = useState<string | undefined>(exam.questions[0]?.id);
  const [bulkSelected, setBulkSelected] = useState<string[]>([]);
  const [bulkPreview, setBulkPreview] = useState(false);
  const [replacePolicies, setReplacePolicies] = useState(true);
  const [bulkAnswers, setBulkAnswers] = useState<Record<string, string[]>>({});
  const [bulkResult, setBulkResult] = useState('');
  const [kind, setKind] = useState<Kind>('single_choice');
  const question = exam.questions.find(item => item.id === selected);
  const index = question ? exam.questions.indexOf(question) : -1;
  const patch = (values: Partial<Exam>) => change({ ...exam, ...values });
  const updateQuestion = (values: Partial<Question>) => patch({ questions: exam.questions.map(item =>
    item.id === selected ? { ...item, ...values } : item) });
  function updateOptions(options: string[]) {
    if (!question) return;
    const optionIds = question.options.map((option, position) => question.option_ids?.[position] ?? `legacy:${option}:${position}`);
    const nextIds = options.map((option, position) => {
      const previousPosition = question.options.indexOf(option);
      return previousPosition >= 0 ? optionIds[previousPosition] : optionIds[position] ?? crypto.randomUUID();
    });
    const scoring = question.scoring;
    const answerPosition = question.answer_key
      ? (question.option_ids?.indexOf(question.answer_key.correct_option_id) ?? -1) >= 0
        ? question.option_ids!.indexOf(question.answer_key.correct_option_id)
        : question.options.indexOf(question.answer_key.correct_option_id)
      : -1;
    const answerKey = answerPosition >= 0 && nextIds[answerPosition]
      ? { correct_option_id: nextIds[answerPosition] }
      : null;
    updateQuestion({ options, option_ids: nextIds, answer_key: answerKey, scoring: scoring && {
      ...scoring,
      correct_options: scoring.correct_options.map(option => {
        const position = question.options.indexOf(option);
        return position >= 0 && options[position] !== undefined ? options[position] : option;
      }).filter(option => options.includes(option)),
    } });
  }
  function selectAnswer(optionId: string) {
    if (!question) return;
    const selectedIndex = question.options.findIndex((_, position) =>
      (question.option_ids?.[position] ?? question.options[position]) === optionId);
    const optionIds = question.options.map((_, position) => question.option_ids?.[position] ?? crypto.randomUUID());
    const option_id = selectedIndex >= 0 ? optionIds[selectedIndex] : optionId;
    updateQuestion({ option_ids: optionIds, answer_key: { correct_option_id: option_id } });
  }
  function move(offset: number) {
    const questions = [...exam.questions];
    const target = index + offset;
    if (index < 0 || target < 0 || target >= questions.length) return;
    [questions[index], questions[target]] = [questions[target], questions[index]];
    patch({ questions });
  }
  function addQuestion() {
    const item = newQuestion(kind);
    patch({ questions: [...exam.questions, item] });
    select(item.id);
  }
  const assigned = exam.questions.reduce((sum, item) => sum + item.score, 0);
  const manualNumbers = new Set(exam.questions.map(item => item.number.trim()).filter(Boolean));
  let next = 1;
  const numbers = exam.questions.map(item => {
    if (item.number.trim()) return item.number.trim();
    while (manualNumbers.has(String(next))) next++;
    return String(next++);
  });
  const bulkTargets = exam.questions.filter(item => bulkSelected.includes(item.id) && item.kind === 'multiple_choice');
  const source = question?.kind === 'multiple_choice' && bulkSelected.includes(question.id) && question.scoring ? question
    : exam.questions.find(item => bulkSelected.includes(item.id) && item.kind === 'multiple_choice' && item.scoring);
  const bulkSkipped = bulkTargets.filter(item => !replacePolicies && item.scoring);
  const bulkCompatible = bulkTargets.filter(item => (replacePolicies || !item.scoring) && source?.scoring &&
    source.scoring.default_score <= item.score && source.scoring.rules.every(rule => rule.score <= item.score));
  const bulkIncompatible = bulkTargets.filter(item => !bulkSkipped.includes(item) && source?.scoring &&
    (source.scoring.default_score > item.score || source.scoring.rules.some(rule => rule.score > item.score)));
  return <div className="editor-grid">
    <div>
      <section><h2>Examination details</h2>
        <Field label="Examination name"><input value={exam.name} maxLength={120} onChange={event => patch({ name: event.target.value })} /></Field>
        <Field label="Subtitle"><input value={exam.subtitle} maxLength={160} onChange={event => patch({ subtitle: event.target.value })} /></Field>
        <Field label="Description"><textarea value={exam.description} maxLength={500} onChange={event => patch({ description: event.target.value })} /></Field>
        <div className="pair">
          <Field label="Duration (min)"><input type="number" min="0" max="1440" value={exam.duration} onChange={event => patch({ duration: +event.target.value })} /></Field>
          <Field label="Total score"><input type="number" min="0" step="any" value={exam.total_score} onChange={event => patch({ total_score: +event.target.value })} /></Field>
        </div>
        <Field label="Status"><select value={exam.status} onChange={event => patch({ status: event.target.value as Exam['status'] })}>
          <option value="draft">Draft</option><option value="ready">Ready</option><option value="finished">Finished</option></select></Field>
      </section>
      <section><h2>Student fields</h2>
        {exam.fields.map((field, position) => <div className="inline-row" key={field.id}>
          <input aria-label={`Student field ${position + 1}`} maxLength={100} value={field.label} onChange={event => patch({ fields: exam.fields.map(item => item.id === field.id ? { ...item, label: event.target.value } : item) })} />
          <IconButton label={`Remove student field ${position + 1}`} onClick={() => patch({ fields: exam.fields.filter(item => item.id !== field.id) })}><Trash2 size={15} /></IconButton>
        </div>)}
        <Button variant="soft" onClick={() => patch({ fields: [...exam.fields, { id: crypto.randomUUID(), label: 'Custom field' }] })}><Plus size={15} /> Add field</Button>
      </section>
      <section><h2>Question groups</h2>
        {exam.sections.map((group, position) => <div className="inline-row" key={group.id}>
          <input aria-label={`Question group ${position + 1}`} maxLength={100} value={group.label} onChange={event => patch({ sections: exam.sections.map(item => item.id === group.id ? { ...item, label: event.target.value } : item) })} />
          <IconButton label={`Remove group ${position + 1}`} onClick={() => patch({ sections: exam.sections.filter(item => item.id !== group.id), questions: exam.questions.map(item => item.section_id === group.id ? { ...item, section_id: null } : item) })}><Trash2 size={15} /></IconButton>
        </div>)}
        <Button variant="soft" onClick={() => patch({ sections: [...exam.sections, { id: crypto.randomUUID(), label: 'New group' }] })}><Plus size={15} /> Add group</Button>
      </section>
    </div>
    <section><div className="section-heading"><h2>Questions</h2><span className="mono">{assigned} / {exam.total_score} pts</span></div>
      <AnswerKeyImport exam={exam} onApply={questions => {
        patch({ questions });
        if (!question) select(questions[0]?.id);
      }} />
      <div className="inline-row"><select aria-label="New question type" value={kind} onChange={event => setKind(event.target.value as Kind)}>
        {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select><Button onClick={addQuestion}><Plus size={15} /> Add question</Button></div>
      <div className="inline-row">
        <Button type="button" color="red" variant="soft" disabled={!exam.questions.length} onClick={() => {
          if (!window.confirm(`Clear all ${exam.questions.length} question(s) from “${exam.name || 'Untitled examination'}”? Save the examination to keep this change.`)) return;
          onClearQuestions();
          select(undefined);
          setBulkSelected([]);
          setBulkPreview(false);
          setReplacePolicies(true);
          setBulkAnswers({});
          setBulkResult('');
        }}><Trash2 size={15} /> Clear all questions</Button>
      </div>
      {exam.questions.length === 0 && <p className="muted">No questions yet.</p>}
      <div className="question-list">{exam.questions.map((item, position) => <div className={`question-row-wrap${item.kind === 'multiple_choice' ? '' : ' without-checkbox'}`} key={item.id}>
        {item.kind === 'multiple_choice' && <input type="checkbox" aria-label={`Select question ${numbers[position]} for bulk scoring`}
          checked={bulkSelected.includes(item.id)} onChange={event => setBulkSelected(current => event.target.checked
            ? [...current, item.id] : current.filter(id => id !== item.id))} />}
        <button type="button" className="question-row" aria-pressed={item.id === selected} onClick={() => select(item.id)}>
          <span className="mono">{numbers[position]}</span><span>{item.title || kinds[item.kind]}</span><span className="mono">{item.score} pts</span>
        </button>
      </div>)}</div>
      <div className="bulk-scoring">
        <Button type="button" variant="soft" disabled={!bulkTargets.length} onClick={() => { setBulkResult(''); setBulkPreview(true); }}>
          <Files size={15} /> Apply Scoring Policy to Selected Questions
        </Button>
        {!!bulkTargets.length && <span className="muted">Edit the shared rules on a selected multiple-choice question before previewing.</span>}
      </div>
      {bulkPreview && <section className="bulk-preview" role="dialog" aria-modal="true" aria-labelledby="bulk-preview-title">
        <h3 id="bulk-preview-title">Apply scoring policy</h3>
        {!source?.scoring ? <p role="alert">Select a question with a configured scoring policy to use as the source.</p> : <>
          <Field label="Policy source"><select value={source.id} onChange={event => select(event.target.value)}>
            {bulkTargets.map(item => <option key={item.id} value={item.id}>{item.title || `Question ${numbers[exam.questions.indexOf(item)]}`}</option>)}
          </select></Field>
          <Field label="Existing policies"><select value={replacePolicies ? 'replace' : 'skip'} onChange={event => setReplacePolicies(event.target.value === 'replace')}>
            <option value="replace">Replace existing policies</option><option value="skip">Apply only to questions without custom policies</option>
          </select></Field>
          <div className="bulk-preview-list" aria-label="Affected questions">
            {bulkTargets.map(item => <div key={item.id}>
              <p>{item.title || `Question ${numbers[exam.questions.indexOf(item)]}`} ({item.score} pts): {' '}
                {bulkSkipped.includes(item) ? 'Skipped: existing policy' : bulkIncompatible.includes(item)
                  ? 'Incompatible: policy awards exceed maximum score' : item.scoring
                    ? 'Will apply; correct options preserved' : 'Will apply; choose correct options below'}</p>
              {!bulkSkipped.includes(item) && !bulkIncompatible.includes(item) && !item.scoring && <fieldset className="scoring-group">
                <legend>Correct options for {item.title || `Question ${numbers[exam.questions.indexOf(item)]}`}</legend>
                <div className="answer-key">{item.options.map((option, position) => <Field key={position} label={`Answer ${item.id} ${option}`}>
                  <input type="checkbox" checked={(bulkAnswers[item.id] ?? []).includes(option)} onChange={event => setBulkAnswers(current => ({
                    ...current, [item.id]: event.target.checked ? [...(current[item.id] ?? []), option]
                      : (current[item.id] ?? []).filter(answer => answer !== option),
                  }))} />
                </Field>)}</div>
                {!(bulkAnswers[item.id] ?? []).length && <p role="alert">Choose at least one correct option.</p>}
              </fieldset>}
            </div>)}
          </div>
          <p className="muted">{bulkCompatible.filter(item => item.scoring || (bulkAnswers[item.id] ?? []).length > 0).length} ready, {bulkSkipped.length} skipped, {bulkIncompatible.length} incompatible.</p>
          <div className="actions">
            <Button type="button" variant="soft" onClick={() => setBulkPreview(false)}>Cancel</Button>
            <Button type="button" disabled={!bulkCompatible.length || bulkCompatible.some(item => !item.scoring && !(bulkAnswers[item.id] ?? []).length)} onClick={() => {
              const policy = source.scoring!;
              const appliedIds = bulkCompatible.map(item => item.id);
              patch({ questions: exam.questions.map(item => appliedIds.includes(item.id)
                ? { ...item, scoring: { ...policy, correct_options: item.scoring?.correct_options ?? bulkAnswers[item.id] } } : item) });
              setBulkResult(`Applied to ${appliedIds.length} questions; skipped ${bulkSkipped.length}; failed ${bulkIncompatible.length}.`);
              setBulkPreview(false);
            }}>Apply to {bulkCompatible.length} questions</Button>
          </div>
        </>}
        {!source?.scoring && <Button type="button" variant="soft" onClick={() => setBulkPreview(false)}>Close</Button>}
      </section>}
      {bulkResult && <p role="status" className="bulk-result">{bulkResult}</p>}
      {question && <div className="question-edit" key={question.id}>
        <div className="section-heading"><h3>Question {numbers[index]}</h3><div className="actions">
          <IconButton label="Move question up" disabled={index <= 0} onClick={() => move(-1)}><ArrowUp size={15} /></IconButton>
          <IconButton label="Move question down" disabled={index >= exam.questions.length - 1} onClick={() => move(1)}><ArrowDown size={15} /></IconButton>
          <IconButton label="Delete question" onClick={() => { patch({ questions: exam.questions.filter(item => item.id !== selected) }); select(undefined); }}><Trash2 size={15} /></IconButton>
        </div></div>
        <div className="pair">
          <Field label="Manual number"><input placeholder="Automatic" maxLength={20} value={question.number} onChange={event => updateQuestion({ number: event.target.value })} /></Field>
          <Field label="Maximum score"><input type="number" min="0" step="any" value={question.score} onChange={event => updateQuestion({ score: +event.target.value })} /></Field>
        </div>
        <Field label="Title or instruction"><textarea maxLength={400} value={question.title} onChange={event => updateQuestion({ title: event.target.value })} /></Field>
        <div className="pair">
          <Field label="Question type"><select value={question.kind} onChange={event => updateQuestion({ kind: event.target.value as Kind,
            scoring: null, answer_key: null, reference_answers: ['single_choice', 'multiple_choice'].includes(event.target.value) ? [] : question.reference_answers,
            option_ids: question.options.map((option, position) => question.option_ids?.[position] ?? option) })}>
            {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
          <Field label="Question group"><select value={question.section_id ?? ''} onChange={event => updateQuestion({ section_id: event.target.value || null })}>
            <option value="">None</option>{exam.sections.map(group => <option key={group.id} value={group.id}>{group.label}</option>)}</select></Field>
        </div>
        {(question.kind === 'single_choice' || question.kind === 'multiple_choice') && <>
          <Field label="Option count"><select value={question.options.length} onChange={event => updateOptions(Array.from({ length: +event.target.value }, (_, position) => question.options[position] ?? String.fromCharCode(65 + position)))}>
            {Array.from({ length: 11 }, (_, position) => <option key={position + 2}>{position + 2}</option>)}</select></Field>
          <div className="option-grid">{question.options.map((option, position) => <Field key={position} label={`Option ${position + 1}`}>
            <input maxLength={16} value={option} onChange={event => {
              const renamed = event.target.value;
              const scoring = question.scoring;
              const options = question.options.map((item, optionIndex) => optionIndex === position ? renamed : item);
              const optionIds = question.options.map((item, optionIndex) => question.option_ids?.[optionIndex] ?? `legacy:${item}:${optionIndex}`);
              const selectedLegacyPosition = question.answer_key
                ? question.options.indexOf(question.answer_key.correct_option_id)
                : -1;
              const answerKey = question.kind === 'single_choice' && (question.answer_key || selectedLegacyPosition >= 0)
                ? { correct_option_id: selectedLegacyPosition >= 0 ? optionIds[selectedLegacyPosition] : question.answer_key!.correct_option_id }
                : question.answer_key;
              updateQuestion({ options,
                option_ids: optionIds,
                answer_key: answerKey,
                scoring: scoring && { ...scoring, correct_options: scoring.correct_options.map(item => item === option ? renamed : item) },
              });
            }} />
          </Field>)}</div>
        </>}
        <div className="pair">
          <Field label="Block width (mm)"><input type="number" min="20" max="280" step="any" placeholder="Column width" value={question.width_mm ?? ''} onChange={event => updateQuestion({ width_mm: event.target.value === '' ? null : +event.target.value })} /></Field>
          {question.kind === 'fill_blank' && <Field label="Answer blanks"><input type="number" min="1" max="20" value={question.blanks} onChange={event => {
            const blanks = +event.target.value;
            updateQuestion({ blanks, reference_answers: question.reference_answers?.slice(0, Math.max(blanks, 0)) });
          }} /></Field>}
          {(question.kind === 'short_answer' || question.kind === 'written') && <Field label="Writing height (mm)"><input type="number" min="10" max="235" step="any" value={question.height_mm} onChange={event => updateQuestion({ height_mm: +event.target.value })} /></Field>}
        </div>
        {question.kind !== 'single_choice' && question.kind !== 'multiple_choice' && <section className="reference-answers" aria-labelledby="reference-answers-heading">
          <h4 id="reference-answers-heading">Reference answers</h4>
          <p className="muted">Required for Haiku automatic grading. Add at least one reference answer and rubric point(s); leave blank to use manual grading.</p>
          {question.kind === 'fill_blank'
            ? <div className="option-grid">{Array.from({ length: question.blanks }, (_, position) => <Field key={position} label={`Blank ${position + 1}`}>
              <input maxLength={400} value={question.reference_answers?.[position] ?? ''} onChange={event => {
                const reference = Array.from({ length: question.blanks }, (_, index) => question.reference_answers?.[index] ?? '');
                reference[position] = event.target.value;
                let end = reference.length;
                while (end > 0 && reference[end - 1].trim() === '') end -= 1;
                updateQuestion({ reference_answers: reference.slice(0, end) });
              }} />
            </Field>)}</div>
            : <Field label="Reference answer"><textarea maxLength={400} value={question.reference_answers?.[0] ?? ''}
              onChange={event => updateQuestion({ reference_answers: event.target.value.trim() ? [event.target.value] : [] })} /></Field>}
          <div className="rubric-editor">
            <h4>Rubric</h4>
            <p className="muted">Define how the maximum score is awarded. Rubric points must not exceed {question.score}.</p>
            {(question.rubric ?? []).map((point, index) => <div className="pair" key={index}>
              <Field label={`Criterion ${index + 1}`}><input maxLength={400} value={point.criterion} onChange={event => {
                const rubric = [...(question.rubric ?? [])]; rubric[index] = { ...point, criterion: event.target.value };
                updateQuestion({ rubric });
              }} /></Field>
              <Field label="Points"><input type="number" min="0" max={question.score} step="any" value={point.points} onChange={event => {
                const rubric = [...(question.rubric ?? [])]; rubric[index] = { ...point, points: +event.target.value };
                updateQuestion({ rubric });
              }} /></Field>
              <Button type="button" variant="soft" color="red" onClick={() => updateQuestion({ rubric: (question.rubric ?? []).filter((_, itemIndex) => itemIndex !== index) })}>Remove</Button>
            </div>)}
            <Button type="button" variant="soft" onClick={() => updateQuestion({ rubric: [...(question.rubric ?? []), { criterion: `Criterion ${(question.rubric ?? []).length + 1}`, points: 0 }] })}>Add rubric point</Button>
          </div>
        </section>}
        {question.kind === 'single_choice' && <section className="answer-key-editor" aria-labelledby="answer-key-heading">
          <h4 id="answer-key-heading">Answer Key</h4>
          <p className="muted">Choose the one correct option.</p>
          <div className="answer-key">{question.options.map((option, position) => {
            const optionId = question.option_ids?.[position] ?? option;
            return <Field label={`Correct answer: ${option}`} key={optionId}>
              <input type="radio" name={`answer-key-${question.id}`} checked={question.answer_key?.correct_option_id === optionId}
                onChange={() => selectAnswer(optionId)} />
            </Field>;
          })}</div>
          {!question.answer_key && <p role="alert">Select a correct answer before scoring this question.</p>}
          {question.answer_key && <p role="status">Correct answer: {question.options[question.option_ids?.indexOf(question.answer_key.correct_option_id) ?? -1] ?? question.answer_key.correct_option_id}</p>}
        </section>}
        {question.kind === 'multiple_choice' && <ScoringEditor question={question} change={scoring => updateQuestion({ scoring })} />}
      </div>}
    </section>
  </div>;
}

function ScanWorkspace({ projects, sessions, setSessions, selectedExamId, setSelectedExamId, active: selectedScan, setActive, perform, busy }: {
  projects: Project[]; sessions: ScanSession[]; setSessions: React.Dispatch<React.SetStateAction<ScanSession[]>>;
  selectedExamId: string; setSelectedExamId: (id: string) => void;
  active: ScanSession | undefined; setActive: React.Dispatch<React.SetStateAction<ScanSession | undefined>>;
  perform: (action: () => Promise<void>) => void; busy: boolean;
}) {
  const project = projects.find(item => item.exam.id === selectedExamId) ?? projects[0];
  const examId = project?.exam.id ?? '';
  const examSessions = sessions.filter(session => session.examination_id === examId);
  const active = selectedScan?.examination_id === examId ? selectedScan : undefined;
  const [draftScores, setDraftScores] = useState<Record<string, string>>({});
  const [draftComments, setDraftComments] = useState<Record<string, string>>({});
  const [draftBlankScores, setDraftBlankScores] = useState<Record<string, Record<number, string>>>({});
  const [candidateName, setCandidateName] = useState('');
  const [candidateId, setCandidateId] = useState('');
  const [editingCandidateId, setEditingCandidateId] = useState<string>();
  const [filter, setFilter] = useState<'all' | 'pending' | 'graded' | 'review'>('all');
  const [uploading, setUploading] = useState(false);
  const [history, setHistory] = useState<{
    scanId: string; runs: OcrRun[]; grades?: AutoGradeRecord[]; loading: boolean; error?: string;
  }>();
  const historyRequest = useRef<AbortController | null>(null);
  const [marking, setMarking] = useState(false);
  const [markingStatus, setMarkingStatus] = useState('');
  const automaticIdentity = active?.candidate.status === 'confirmed' &&
    ['qr', 'barcode'].includes(active.candidate.source);
  const showCandidateForm = !automaticIdentity || editingCandidateId === active?.id;
  useEffect(() => {
    setDraftScores({});
    setDraftComments({});
    setDraftBlankScores({});
  }, [active?.id]);
  const identity = active?.candidate;
  const scanId = active?.id;
  useEffect(() => { setMarkingStatus(''); }, [scanId]);
  const candidateChanged = candidateId.trim() !== (identity?.external_id ?? '') ||
    candidateName.trim() !== (identity?.display_name ?? '');
  const candidateCrops = active?.candidate_field_crops ?? [];
  const qrCrops = active?.candidate_qr_crops ?? [];
  const originalFileKey = active?.original_path?.split(/[\\/]/).pop();
  const matchedPages = active?.pages.filter(page => page.status === 'matched') ?? [];
  useEffect(() => {
    setCandidateName(identity?.display_name ?? '');
    setCandidateId(identity?.external_id ?? '');
    setEditingCandidateId(undefined);
  }, [scanId, identity?.display_name, identity?.external_id, identity?.source, identity?.status]);
  async function upload(file?: File) {
    if (!file || !examId) return;
    setUploading(true);
    const payload = new FormData();
    payload.set('examination_id', examId);
    payload.set('file', file);
    try {
      const response = await fetch('/api/scans', { method: 'POST', body: payload });
      if (!response.ok) throw new Error((await response.json()).detail || `Upload failed (${response.status})`);
      const session = await response.json() as ScanSession;
      setActive(session);
      setSessions([session, ...sessions]);
    } finally { setUploading(false); }
  }
  const questionNumbers = new Map(project?.exam.questions.map((question, index) => [question.id, question.number || String(index + 1)]) ?? []);
  const refreshScanHistory = useCallback(async (id: string) => {
    historyRequest.current?.abort();
    const controller = new AbortController();
    historyRequest.current = controller;
    setHistory(current => ({ ...(current?.scanId === id ? current : { scanId: id, runs: [] }), loading: true, error: undefined }));
    const path = `/scans/${encodeURIComponent(id)}`;
    const [ocr, grades] = await Promise.allSettled([
      api<OcrRun[]>(`${path}/ocr`, 'GET', undefined, controller.signal),
      api<AutoGradeRecord[]>(`${path}/grades/automatic`, 'GET', undefined, controller.signal),
    ]);
    if (controller.signal.aborted) return false;
    const errors = [ocr, grades].flatMap(result => result.status === 'rejected' ? [message(result.reason)] : []);
    setHistory(current => current?.scanId === id ? {
      scanId: id, loading: false, error: errors.join(' · ') || undefined,
      runs: ocr.status === 'fulfilled' ? [...ocr.value].sort((a, b) => b.created_at.localeCompare(a.created_at)) : current.runs,
      grades: grades.status === 'fulfilled' ? grades.value : current.grades,
    } : current);
    return errors.length === 0;
  }, []);
  useEffect(() => {
    if (scanId) void refreshScanHistory(scanId);
    return () => historyRequest.current?.abort();
  }, [scanId, refreshScanHistory]);
  const currentHistory = history?.scanId === scanId ? history : undefined;
  function latestAutoGrade(questionId: string) {
    return (currentHistory?.grades ?? active?.auto_grade_history ?? []).filter(item => item.question_id === questionId).at(-1);
  }
  function blankValues(questionId: string): Record<number, string> {
    const saved = active?.manual_grades[questionId]?.blank_scores ?? {};
    return { ...Object.fromEntries(Object.entries(saved).map(([index, value]) => [index, String(value)])), ...draftBlankScores[questionId] };
  }
  function commentValue(questionId: string) {
    return draftComments[questionId] ?? active?.manual_grades[questionId]?.comment ?? '';
  }
  function scoreValue(questionId: string) {
    const blanks = Object.values(blankValues(questionId)).filter(value => value !== '');
    if (blanks.length) return String(blanks.reduce((total, value) => total + Number(value), 0));
    if (draftScores[questionId] !== undefined) return draftScores[questionId];
    const savedScore = active?.manual_grades[questionId]?.score ?? active?.manual_scores[questionId];
    if (savedScore !== undefined) return String(savedScore);
    if (!currentHistory || currentHistory.loading || currentHistory.error) return '';
    const latestOcr = currentHistory.runs.find(run => run.result.question_id === questionId);
    const latest = latestAutoGrade(questionId);
    return latestOcr?.completed_at && latestOcr.result.ocr_status === 'validated' && latestOcr.result.auto_grading_allowed &&
      latest?.status === 'complete' && latest.score != null && Number.isFinite(latest.score) &&
      latest.original_text === latestOcr.result.recognized_text && Date.parse(latest.created_at) >= Date.parse(latestOcr.completed_at)
      ? String(latest.score) : '';
  }
  async function recognizeAndMark() {
    if (!active) return;
    setMarking(true);
    setMarkingStatus('Recognizing answers, validating with Jev, and marking…');
    try {
      await api(`/scans/${encodeURIComponent(active.id)}/ocr`, 'POST');
      const refreshed = await refreshScanHistory(active.id);
      setMarkingStatus(refreshed
        ? 'OCR & Mark finished. Review the results and select Save grading to confirm scores.'
        : 'OCR & Mark finished. Reload OCR history to check the results.');
    } catch (reason) {
      await refreshScanHistory(active.id);
      setMarkingStatus('OCR & Mark stopped. Review any completed results before retrying.');
      throw reason;
    } finally {
      setMarking(false);
    }
  }
  async function saveScores() {
    if (!active || !project) return;
    let result = active;
    for (const questionId of Object.keys(active.subjective_crops)) {
      const value = scoreValue(questionId);
      if (value === '') continue;
      const blankScores = Object.fromEntries(Object.entries(blankValues(questionId))
        .filter(([, blankScore]) => blankScore !== '').map(([index, blankScore]) => [index, Number(blankScore)]));
      const score = Number(value);
      const comment = commentValue(questionId);
      const existing = result.manual_grades[questionId];
      if (existing?.status === 'complete' && existing.score === score && existing.comment === comment &&
        Object.keys(existing.blank_scores).length === Object.keys(blankScores).length &&
        Object.entries(blankScores).every(([index, points]) => existing.blank_scores[Number(index)] === points)) continue;
      const saved = await api<ScanSession>(`/scans/${encodeURIComponent(active.id)}/grades/${encodeURIComponent(questionId)}`, 'PUT', {
        score, comment, status: 'complete', blank_scores: blankScores, graded_by: result.candidate.display_name || '',
      });
      result = saved;
      setActive(current => current?.id === saved.id ? saved : current);
      setSessions(current => current.map(item => item.id === saved.id ? saved : item));
    }
  }
  async function saveCandidate() {
    if (!active || !candidateId.trim()) return;
    const result = await api<ScanSession>(`/scans/${active.id}/candidate`, 'PUT', {
      candidate_id: null, external_id: candidateId.trim(), display_name: candidateName.trim(),
      source: 'manual', status: 'confirmed', reviewed_by: null,
    });
    setActive({ ...result, manual_scores: active.manual_scores, manual_grades: active.manual_grades });
    setSessions(sessions.map(item => item.id === result.id ? result : item));
    setEditingCandidateId(undefined);
  }
  return <div className="scan-workspace">
    <section><h2>Import scan</h2>
      <div className="scan-upload">
        <Field label="Examination"><select value={examId} disabled={busy || !examId} onChange={event => {
          setSelectedExamId(event.target.value);
          setActive(undefined);
          setFilter('all');
        }}>
          {!examId && <option value="">No examinations</option>}
          {projects.map(item => <option key={item.exam.id} value={item.exam.id}>{item.exam.name}</option>)}
        </select></Field>
        <label className="upload-control"><Upload size={16} /> {uploading ? 'Processing…' : 'Choose PDF or image'}
          <input type="file" accept="application/pdf,image/*" disabled={busy || !examId}
            onChange={event => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              if (file) perform(() => upload(file));
            }} />
        </label>
        <span className="muted">PDF, PNG, JPEG, TIFF · up to 80 MB</span>
      </div>
    </section>
    <div className="grading-grid">
      <section><div className="section-heading"><h2>Scan tasks</h2><span className="mono">{examSessions.length}</span></div>
        {!examSessions.length && <p className="muted">{busy ? 'Loading scans…' : project ? 'No scans imported for this examination.' : 'No examinations available.'}</p>}
        {examSessions.map(session => <button type="button" className="scan-session" key={session.id} disabled={busy}
          aria-pressed={active?.id === session.id} onClick={() => perform(async () => setActive(await api<ScanSession>(`/scans/${session.id}`)))}>
          <strong>{session.original_filename}</strong><span>{session.status} · {session.pages.length} pages</span>
          {session.candidate.status === 'confirmed' && <span>
            {[session.candidate.display_name, session.candidate.external_id].filter(Boolean).join(' · ')}
          </span>}
        </button>)}
      </section>
      <section className="grade-panel">
        {!active || !project ? <p className="muted">Choose a scan task to review.</p> : <>
          <div className="section-heading"><div><h2>{active.original_filename}</h2><span className="muted">{active.status} · Total {active.total_score} pts</span></div>
            <Button disabled={busy || !Object.keys(active.subjective_crops).length} onClick={() => perform(recognizeAndMark)}>
              <ScanLine size={15} /> {marking ? 'OCR & Mark…' : 'OCR & Mark'}
            </Button>
          </div>
          {markingStatus && <p role="status">{markingStatus}</p>}
          {active.errors.map((item, index) => <p role="alert" className="error" key={index}>{item}</p>)}
          <div className="page-status">{active.pages.map(page => <span key={page.page}>Page {page.page}: {page.status}{page.error ? ` · ${page.error}` : ''}</span>)}</div>
          <div className="candidate-review">
            <h3>Candidate identity</h3>
            {automaticIdentity ? <p>
              <strong>{active.candidate.display_name} · {active.candidate.external_id}</strong>{' '}
              <span className="muted">Matched by {active.candidate.source === 'qr' ? 'QR' : 'barcode'}</span>
            </p> : active.candidate.status === 'confirmed' ? <p className="muted">Identity confirmed manually.</p> :
              <p className="muted">{active.candidate.source === 'qr' ? ({
                unconfirmed: 'No readable candidate QR. Confirm the identity manually.',
                unknown: 'QR does not match this examination’s roster. Confirm the identity manually.',
                conflict: 'Different candidate QRs found. Check the uploaded pages before confirming.',
              })[active.candidate.status] : 'Read the handwritten fields and confirm the candidate identity.'}</p>}
            {!!qrCrops.length && <details className="candidate-qr"><summary>
              QR readout · {qrCrops.filter(crop => crop.decoded).length} of {qrCrops.length} page(s) decoded
            </summary>
              <div className="candidate-crops">{qrCrops.map(crop => <figure key={crop.file_key}>
                <figcaption>Page {crop.page} · {crop.decoded ? 'decoded' : 'no QR decoded'}</figcaption>
                <img alt={`Candidate QR area on page ${crop.page}`} src={`/api/scans/${active.id}/files/${crop.file_key}`} />
              </figure>)}</div>
            </details>}
            {!showCandidateForm ? <Button disabled={busy} onClick={() => setEditingCandidateId(active.id)}>Correct identity</Button> : <>
              {candidateCrops.length ? <div className="candidate-crops">{candidateCrops.map(crop => <figure key={crop.file_key}>
                <figcaption>{crop.label} · Page {crop.page}</figcaption>
                <img alt={`${crop.label} field on page ${crop.page}`} src={`/api/scans/${active.id}/files/${crop.file_key}`} />
              </figure>)}</div> : <p className="muted">No field previews available. Check the scan to read the candidate information.</p>}
              <div className="candidate-sources">
                {!candidateCrops.length && matchedPages.map(page => <a key={page.page} href={`/api/scans/${active.id}/files/pages/${page.page}.png`} target="_blank" rel="noreferrer">View page {page.page}</a>)}
                {originalFileKey && <a href={`/api/scans/${active.id}/files/${encodeURIComponent(originalFileKey)}`} download={active.original_filename}>Download original scan</a>}
              </div>
              <div className="candidate-fields">
                <Field label="Candidate name"><input value={candidateName} disabled={busy} onChange={event => setCandidateName(event.target.value)} /></Field>
                <Field label="Candidate ID"><input value={candidateId} disabled={busy} onChange={event => setCandidateId(event.target.value)} /></Field>
                <Button disabled={busy || !candidateId.trim() || (active.candidate.status === 'confirmed' && !candidateChanged)} onClick={() => void perform(saveCandidate)}>Confirm identity</Button>
                {automaticIdentity && <Button disabled={busy} onClick={() => {
                  setCandidateName(active.candidate.display_name);
                  setCandidateId(active.candidate.external_id ?? '');
                  setEditingCandidateId(undefined);
                }}>Cancel</Button>}
              </div>
            </>}
          </div>
          <details className="objective-section"><summary>Objective answers ({active.answers.length})</summary>
            {active.answers.map(answer => <div className="answer-result" key={answer.question_id}>
              <strong>Q{questionNumbers.get(answer.question_id) ?? answer.question_id}</strong>
              <span>{answer.selected_options.join(', ') || 'No mark'} · {answer.status}</span>
              <span>{Math.round(answer.confidence * 100)}% · {answer.score ?? 'Needs review'} pts</span>
            </div>)}
          </details>
          <div className="grading-heading"><div><h3>Manual grading</h3>
            <span className="muted">{Object.keys(active.manual_grades).length} / {Object.keys(active.subjective_crops).length} complete</span></div>
            <label className="filter-control">Filter <select value={filter} onChange={event => setFilter(event.target.value as typeof filter)}>
              <option value="all">All</option><option value="pending">Pending</option><option value="graded">Graded</option><option value="review">Needs review</option>
            </select></label>
          </div>
          <div className="section-heading"><span>Answer regions</span>
            <Field label="Filter"><select value={filter} onChange={event => setFilter(event.target.value as typeof filter)}>
              <option value="all">All</option><option value="pending">Pending</option><option value="graded">Graded</option><option value="review">Needs review</option>
            </select></Field></div>
          {Object.entries(active.subjective_crops).filter(([questionId]) => filter === 'all' ||
            (filter === 'pending' && !active.manual_grades[questionId]) ||
            (filter === 'graded' && active.manual_grades[questionId]?.status === 'complete') ||
            (filter === 'review' && active.manual_grades[questionId]?.status === 'needs_review')).map(([questionId, paths]) => {
            const question = project.exam.questions.find(item => item.id === questionId);
            const number = questionNumbers.get(questionId) ?? questionId;
            const latestAuto = latestAutoGrade(questionId);
            const blanks = blankValues(questionId);
            return <div className="subjective-item" key={questionId}>
            <div className="section-heading"><strong>Q{number}</strong>
              <Field label="Score"><input aria-label={`Score for question ${number}`} type="number" min="0"
                max={question?.score ?? 10000} step="any"
                value={scoreValue(questionId)} readOnly={Object.values(blanks).some(value => value !== '')}
                onChange={event => setDraftScores(current => ({ ...current, [questionId]: event.target.value }))} /></Field>
               {question?.kind === 'fill_blank' &&
                <div className="blank-score-list">{Array.from({ length: question.blanks }, (_, index) =>
                  <Field key={index} label={`Blank ${index + 1}`}><input aria-label={`Blank ${index + 1} score`} type="number" min="0" step="any"
                    value={blanks[index] ?? ''}
                    onChange={event => setDraftBlankScores(current => ({ ...current, [questionId]: { ...current[questionId], [index]: event.target.value } }))} /></Field>)}</div>}
            </div>
            <Field label="Comment"><textarea value={commentValue(questionId)} onChange={event => setDraftComments(current => ({ ...current, [questionId]: event.target.value }))} /></Field>
            {!!question?.reference_answers?.length &&
              <p className="reference-hint">Reference: {question.reference_answers.join(' · ')}</p>}
            {latestAuto && <div className="auto-grade-result">
              <strong>Automatic grade: {latestAuto.score ?? 'Manual review'} / {latestAuto.max_score} · {latestAuto.status}</strong>
              <p>{latestAuto.reasoning}</p>
              {latestAuto.error && <p className="error">Haiku error: {latestAuto.error}</p>}
              {!!latestAuto.rubric_breakdown.length && <ul>{latestAuto.rubric_breakdown.map(item =>
                <li key={item.criterion}>{item.criterion}: {item.score}</li>)}</ul>}
              {latestAuto.method === 'ai' && <small>{[
                latestAuto.model,
                latestAuto.confidence != null ? `confidence ${latestAuto.confidence}` : null,
                latestAuto.source_version,
              ].filter(Boolean).join(' · ')}</small>}
              {latestAuto.method === 'ai' && <Button size="1" variant="soft" disabled={busy || !!active.manual_grades[questionId] || latestAuto.status === 'complete'} onClick={() => void perform(async () => {
                const scanPath = `/scans/${encodeURIComponent(active.id)}`;
                try {
                  await api<AutoGradeRecord>(`${scanPath}/grades/automatic/${encodeURIComponent(questionId)}`, 'POST');
                } finally {
                  await refreshScanHistory(active.id);
                }
              })}>Retry Haiku grading</Button>}
            </div>}
            <small>Maximum {question?.score ?? 0} points · revision {active.manual_grades[questionId]?.revision ?? 0} · {active.manual_grades[questionId]?.status ?? 'pending'}</small>
            <div className="crop-list">{paths.map((path, index) => <img key={path} alt={`Question crop page ${index + 1}`}
              src={`/api/scans/${active.id}/files/${path.split('/').slice(-2).join('/')}`} />)}</div>
            <OcrResults key={`${active.id}:${questionId}`} scanId={active.id} questionId={questionId} number={String(number)} disabled={busy}
              runs={currentHistory?.runs.filter(run => run.result.question_id === questionId) ?? []}
              loading={currentHistory?.loading ?? true} historyError={currentHistory?.error}
              onRecognize={action => void perform(action)} refreshHistory={() => refreshScanHistory(active.id)} />
          </div>; })}
          {!!Object.keys(active.subjective_crops).length && <Button disabled={busy} onClick={() => void perform(saveScores)}><Save size={15} /> Save grading</Button>}
        </>}
      </section>
    </div>
  </div>;
}

type Screen = 'exams' | 'templates' | 'editor' | 'designer' | 'scans' | 'settings';

function Settings() {
  const [jev, setJev] = useState({ baseUrl: '', model: '', apiKey: '', configured: false });
  const [haiku, setHaiku] = useState({ baseUrl: '', model: '', apiKey: '', configured: false });
  const [busy, setBusy] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    void Promise.all([
      api<{ configured: boolean }>('/jev/status').then(result => setJev(current => ({ ...current, configured: result.configured }))),
      api<{ configured: boolean }>('/haiku/status').then(result => setHaiku(current => ({ ...current, configured: result.configured }))),
    ]).catch(failure => setError(message(failure)));
  }, []);

  function normalizeBaseUrl(value: string) {
    const trimmed = value.trim().replace(/\/+$/, '');
    if (/^https:\/\/api\.kourichat\.com$/i.test(trimmed) || /^https:\/\/api\.kouri\.chat$/i.test(trimmed)) return `${trimmed}/v1`;
    return trimmed;
  }

  async function verifyProvider(provider: 'jev' | 'haiku', values: typeof jev) {
    const endpoint = provider === 'jev' ? '/jev/verify' : '/haiku/verify';
    const result = await api<{ configured: boolean; verified: boolean; model: string }>(endpoint, 'POST', {
      base_url: normalizeBaseUrl(values.baseUrl), model: values.model.trim(), api_key: values.apiKey, timeout: 60,
    });
    const update = provider === 'jev' ? setJev : setHaiku;
    update(current => ({ ...current, configured: result.configured, apiKey: '' }));
    return result.model;
  }

  async function verify(provider: 'jev' | 'haiku') {
    setBusy(true); setError(''); setStatus('');
    try {
      const values = provider === 'jev' ? jev : haiku;
      const model = await verifyProvider(provider, values);
      setStatus(`${provider === 'jev' ? 'Jev' : 'Haiku'} connection verified for ${model}.`);
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }

  async function syncBoth() {
    setBusy(true); setSyncing(true); setError(''); setStatus('');
    try {
      const model = await verifyProvider('jev', jev);
      const synced = { ...jev, model, apiKey: jev.apiKey };
      setHaiku(synced);
      const haikuModel = await verifyProvider('haiku', synced);
      setStatus(`Both connections verified. Jev: ${model}; Haiku: ${haikuModel}.`);
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); setSyncing(false); }
  }

  function providerForm(title: string, provider: 'jev' | 'haiku', values: typeof jev, update: typeof setJev) {
    return <div className="jev-provider">
      <h3>{title}</h3>
      <Field label="Base URL"><input type="url" autoComplete="url" placeholder="https://provider.example/v1" value={values.baseUrl}
        onChange={event => update(current => ({ ...current, baseUrl: event.target.value }))} /></Field>
      <Field label="Model"><input autoComplete="off" value={values.model}
        onChange={event => update(current => ({ ...current, model: event.target.value }))} /></Field>
      <Field label="API key"><input type="password" autoComplete="new-password" value={values.apiKey}
        onChange={event => update(current => ({ ...current, apiKey: event.target.value }))} /></Field>
      <p className="muted">Request: <code>{normalizeBaseUrl(values.baseUrl) || '…'}/chat/completions</code>. API key stays in backend memory until restart.</p>
      <Button disabled={busy || !values.baseUrl.trim() || !values.model.trim() || !values.apiKey} onClick={() => void verify(provider)}>
        <KeyRound size={15} /> {busy ? 'Verifying…' : `Save and verify ${title}`}
      </Button>
      {values.configured && <p role="status" className="jev-state">{title} is verified and active.</p>}
    </div>;
  }

  return <section className="jev-settings">
    <h2>AI provider connections</h2>
    <p className="muted">Configure Jev semantic validation and Haiku grading independently. Their API keys and settings may use different providers.</p>
    <div className="jev-form">
      {providerForm('Jev', 'jev', jev, setJev)}
      {providerForm('Haiku', 'haiku', haiku, setHaiku)}
      <Button variant="soft" disabled={busy || !jev.baseUrl.trim() || !jev.model.trim() || !jev.apiKey}
        onClick={() => void syncBoth()}>{syncing ? 'Syncing both…' : 'Use Jev settings for both'}</Button>
    </div>
    {status && <p role="status" className="jev-state">{status}</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

function App() {
  const [screen, setScreen] = useState<Screen>('exams');
  const [projects, setProjects] = useState<Project[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [project, setProject] = useState<Project>();
  const [libraryEdit, setLibraryEdit] = useState<Template>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [scanSessions, setScanSessions] = useState<ScanSession[]>([]);
  const [scanExamId, setScanExamId] = useState('');
  const [activeScan, setActiveScan] = useState<ScanSession>();

  async function refresh() {
    const [exams, library] = await Promise.all([api<Project[]>('/exams'), api<Template[]>('/templates')]);
    setProjects(exams);
    setTemplates(library);
  }

  useEffect(() => { void refresh().catch(failure => setError(message(failure))); }, []);
  useEffect(() => {
    if (!dirty) return;
    const prevent = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener('beforeunload', prevent);
    return () => window.removeEventListener('beforeunload', prevent);
  }, [dirty]);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try { await action(); } catch (failure) { setError(message(failure)); } finally { setBusy(false); }
  }

  function open(next: Project) {
    setProject(next);
    setDirty(false);
    setScreen('editor');
  }

  function change(next: Project | ((current: Project) => Project)) {
    setProject(current => typeof next === 'function' ? current && next(current) : next);
    setDirty(true);
    setNotice('');
  }

  function leave(target: 'exams' | 'templates' | 'settings') {
    setError('');
    setNotice('');
    setScreen(target);
  }

  function replace(action: () => Promise<void>) {
    if (!dirty || window.confirm('Discard unsaved examination changes?')) void perform(action);
  }

  function renderExamRecord(item: Project) {
    return <div className="record" key={item.exam.id}>
      <button type="button" className="record-link" onClick={() => replace(async () => open(await api<Project>(`/exams/${item.exam.id}`)))}><ClipboardList size={19} /><span>{item.exam.name}<small>{item.exam.questions.length} questions · {item.template.columns} columns</small></span></button>
      <span className="badge">{item.exam.status}</span>
      <div className="actions">
        <IconButton label={`Duplicate ${item.exam.name}`} disabled={busy} onClick={() => void perform(async () => { await api(`/exams/${item.exam.id}/duplicate`, 'POST'); await refresh(); })}><Copy size={15} /></IconButton>
        <IconButton label={`Delete ${item.exam.name}`} disabled={busy} onClick={() => {
          if (window.confirm(`Delete ${item.exam.name}?`)) void perform(async () => {
            await api(`/exams/${item.exam.id}`, 'DELETE');
            if (project?.exam.id === item.exam.id) { setProject(undefined); setDirty(false); }
            await refresh();
          });
        }}><Trash2 size={15} /></IconButton>
      </div>
    </div>;
  }

  const ongoingExams = projects.filter(item => item.exam.status !== 'finished');
  const finishedExams = projects.filter(item => item.exam.status === 'finished');
  const active = (screen === 'editor' || screen === 'designer') && project;
  return <Theme accentColor="jade" grayColor="sage" radius="small" scaling="100%">
    <div className="app-shell"><aside className="sidebar">
      <div className="brand"><span className="brand-icon"><ScanLine size={23} /></span><strong>OmniGrade</strong></div>
      <nav aria-label="Workspace">
        <button type="button" aria-current={screen === 'exams' ? 'page' : undefined} onClick={() => leave('exams')}><ClipboardList size={18} /> Examinations</button>
        <button type="button" aria-current={screen === 'templates' ? 'page' : undefined} onClick={() => leave('templates')}><LayoutTemplate size={18} /> Templates</button>
        <button type="button" disabled={busy} aria-current={screen === 'scans' ? 'page' : undefined} onClick={() => { setScreen('scans'); void perform(async () => setScanSessions(await api<ScanSession[]>('/scans'))); }}><ScanLine size={18} /> Scans & grading</button>
        {project && <button type="button" aria-current={active ? 'page' : undefined} onClick={() => setScreen('editor')}><Files size={18} /> Current exam</button>}
        <button type="button" aria-current={screen === 'settings' ? 'page' : undefined} onClick={() => leave('settings')}><KeyRound size={18} /> Settings</button>
      </nav>
    </aside><main>
      <header className="masthead"><div className="head-inner">
        <div><div className="eyebrow">{active ? 'Examination workspace' : 'Workspace'}</div><h1>{active ? project.exam.name || 'Untitled examination' : screen === 'templates' ? 'Template library' : screen === 'settings' ? 'Settings' : 'Examinations'}</h1></div>
        <div className="actions">
          {screen === 'exams' && <>
            <Button variant="outline" disabled={busy} onClick={() => replace(async () => { open(await api<Project>('/exams?sample=true', 'POST')); await refresh(); })}><FilePlus2 size={16} /> Load example</Button>
            <Button disabled={busy} onClick={() => replace(async () => { open(await api<Project>('/exams', 'POST')); await refresh(); })}><Plus size={16} /> New examination</Button>
          </>}
          {active && <><span className="save-state" role="status">{notice || (dirty ? 'Unsaved changes' : 'Saved')}</span>
            <Button disabled={busy} onClick={() => void perform(async () => {
              await api<Project>(`/exams/${project.exam.id}`, 'PUT', project);
              setDirty(false); setNotice(project.exam.status === 'draft' ? 'Draft saved' : 'Examination saved'); await refresh();
            })}><Save size={16} /> {project.exam.status === 'draft' ? 'Save draft' : 'Save examination'}</Button></>}
        </div>
      </div>{active && <nav className="tabs" aria-label="Examination">
        <button type="button" aria-current={screen === 'editor' ? 'page' : undefined} onClick={() => setScreen('editor')}>Examination editor</button>
        <button type="button" aria-current={screen === 'designer' ? 'page' : undefined} onClick={() => setScreen('designer')}>Answer sheet designer</button>
      </nav>}</header>
      <div className={`workspace ${screen === 'designer' ? 'wide' : ''}`}>
        {error && <div role="alert" className="error">{error}</div>}
        {screen === 'exams' && <section className="record-section">
          <div className="section-heading"><h2>Recent examinations</h2><span className="mono">{projects.length} saved</span></div>
          {projects.length === 0 && <p className="muted">No saved examinations.</p>}
          {ongoingExams.map(renderExamRecord)}
          {finishedExams.length > 0 && <details className="finished-exams">
            <summary>Finished examinations <span className="mono">({finishedExams.length})</span></summary>
            {finishedExams.map(renderExamRecord)}
          </details>}
        </section>}
        {screen === 'settings' && <Settings />}
        {screen === 'scans' && <ScanWorkspace projects={projects} sessions={scanSessions} setSessions={setScanSessions}
          selectedExamId={scanExamId} setSelectedExamId={setScanExamId}
          active={activeScan} setActive={setActiveScan} perform={perform} busy={busy} />}
        {screen === 'templates' && <div className="editor-grid"><section className="record-section">
          <div className="section-heading"><h2>Saved templates</h2><span className="mono">{templates.length} saved</span></div>
          {templates.length === 0 && <p className="muted">No saved templates.</p>}
          {templates.map(item => <div className="record" key={item.id}>
            <button type="button" className="record-link" onClick={() => void perform(async () => setLibraryEdit(await api<Template>(`/templates/${item.id}`)))}><LayoutTemplate size={18} /><span>{item.name}<small>A4 {item.orientation} · {item.columns} columns</small></span></button>
            <div className="actions">
              <IconButton label={`Duplicate ${item.name}`} disabled={busy} onClick={() => void perform(async () => { await api(`/templates/${item.id}/duplicate`, 'POST'); await refresh(); })}><Copy size={15} /></IconButton>
              <IconButton label={`Delete ${item.name}`} disabled={busy} onClick={() => {
                if (window.confirm(`Delete ${item.name}?`)) void perform(async () => {
                  await api(`/templates/${item.id}`, 'DELETE');
                  if (libraryEdit?.id === item.id) setLibraryEdit(undefined);
                  await refresh();
                });
              }}><Trash2 size={15} /></IconButton>
            </div>
          </div>)}
        </section>{libraryEdit && <section><h2>Edit template</h2><TemplateControls template={libraryEdit} change={setLibraryEdit} />
          <Button disabled={busy} onClick={() => void perform(async () => {
            await api(`/templates/${libraryEdit.id}`, 'PUT', libraryEdit); await refresh(); setNotice('Template saved');
          })}><Save size={15} /> Save template</Button>{notice && <p role="status">{notice}</p>}</section>}</div>}
        {screen === 'editor' && project && <ExamEditor key={`${project.exam.id}-${screen}`} exam={project.exam}
          change={exam => change({ ...project, exam })} onClearQuestions={() => {
            const placements = Object.fromEntries(Object.entries(project.template.placements)
              .filter(([id]) => !id.startsWith('question:')));
            change({ exam: { ...project.exam, questions: [] }, template: { ...project.template, placements } });
          }} />}
        {screen === 'designer' && project && <Designer key={project.exam.id} project={project} templates={templates}
          change={change} refresh={refresh} />}
      </div>
    </main></div>
  </Theme>;
}

createRoot(document.getElementById('root')!).render(<App />);