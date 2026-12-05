export const kinds = {
  single_choice: 'Single choice',
  multiple_choice: 'Multiple choice',
  fill_blank: 'Fill in the blank',
  short_answer: 'Short answer',
  written: 'Written answer',
};

export type Kind = keyof typeof kinds;
export type Label = { id: string; label: string };
export const countVariables = {
  correct_selected_count: 'Correct selected count',
  incorrect_selected_count: 'Incorrect selected count',
  correct_option_count: 'Correct option count',
  selected_option_count: 'Selected option count',
};
export const flagVariables = { is_exact_match: 'Exact match', is_blank: 'Blank answer' };
export const comparisons = ['==', '!=', '>', '>=', '<', '<='] as const;
export type Condition =
  | { variable: keyof typeof countVariables; operator: typeof comparisons[number]; value: number }
  | { variable: keyof typeof flagVariables; operator: '==' | '!='; value: boolean };
export type ScoringRule = { score: number; conditions: Condition[] };
export type ScoringPolicy = { correct_options: string[]; default_score: number; rules: ScoringRule[] };
export type ObjectiveAnswerKey = { correct_option_id: string };
export type Question = {
  id: string;
  number: string;
  title: string;
  kind: Kind;
  score: number;
  options: string[];
  option_ids?: string[];
  answer_key?: ObjectiveAnswerKey | null;
  blanks: number;
  reference_answers?: string[];
  width_mm: number | null;
  height_mm: number;
  section_id: string | null;
  scoring?: ScoringPolicy | null;
  rubric?: { criterion: string; points: number }[];
  acceptable_answers?: string[];
  knowledge_base_version?: string | null;
  source_import_version?: string | null;
  source_import_data?: Record<string, string>;
};
export type Candidate = { id: string; external_id: string; display_name: string };
export type CandidateQRMode = 'none' | 'preprinted' | 'sticker';
export type Exam = {
  id: string;
  name: string;
  subtitle: string;
  description: string;
  duration: number;
  total_score: number;
  status: 'draft' | 'ready' | 'finished';
  candidate_qr_mode?: CandidateQRMode;
  candidates?: Candidate[];
  fields: Label[];
  sections: Label[];
  questions: Question[];
};
export type Box = { x: number; y: number; width: number; height: number };
export type Placement = Box & { page: number };
export type Template = {
  id: string;
  name: string;
  orientation: 'portrait' | 'landscape';
  columns: number;
  margin_mm: number;
  gap_mm: number;
  spacing_mm: number;
  align: 'left' | 'center' | 'right';
  header: string;
  footer: string;
  numbering: boolean;
  minimum_pages: number;
  placements: Record<string, Placement>;
};
export type Project = { exam: Exam; template: Template };
export type ScanAnswer = { question_id: string; status: string; selected_options: string[]; confidence: number; raw: Record<string, number>; score: number | null };
export type ScanPage = { page: number; status: string; matched_template_id: string | null; rotation: number; error: string | null };
export type ManualGrade = { question_id: string; score: number; blank_scores: Record<number, number>; comment: string; graded_by: string; status: 'in_progress' | 'complete' | 'needs_review'; revision: number; updated_at: string };
export type AutoGradeRecord = { id: string; question_id: string; method: 'deterministic' | 'ai' | 'manual'; status: 'complete' | 'manual_required' | 'needs_review' | 'blocked'; score: number | null; max_score: number; original_text: string; reasoning: string; verdict: string; rubric_breakdown: { criterion: string; score: number }[]; confidence: number | null; model: string | null; source_version: string | null; created_at: string; error: string | null };
export type CandidateIdentity = { candidate_id: string | null; external_id: string | null; display_name: string; source: 'manual' | 'barcode' | 'qr' | 'unknown'; status: 'unconfirmed' | 'confirmed' | 'conflict' | 'unknown'; reviewed_by: string | null };
export type CandidateFieldCrop = { field_id: string; label: string; page: number; file_key: string };
export type CandidateQrCrop = { page: number; file_key: string; decoded: boolean };
export type ScanSession = { id: string; examination_id: string; original_filename: string; original_path?: string; status: string; pages: ScanPage[]; answers: ScanAnswer[]; candidate_field_crops?: CandidateFieldCrop[]; candidate_qr_crops?: CandidateQrCrop[]; subjective_crops: Record<string, string[]>; manual_scores: Record<string, number>; manual_grades: Record<string, ManualGrade>; auto_grade_history?: AutoGradeRecord[]; grade_history: { question_id: string; revision: number; score: number; blank_scores: Record<number, number>; comment: string; graded_by: string; saved_at: string }[]; candidate: CandidateIdentity; errors: string[]; total_score: number; updated_at: string };
export type OcrRecognition = { recognized_text: string; confidence: number | null };
export type SemanticValidation = {
  status: 'passed' | 'failed' | 'unavailable'; verdict: 'valid' | 'anomalous' | null;
  confidence: number | null; reason: string | null; anomalies: string[]; issues: string[];
  error_code: string | null; requested_at: string; responded_at: string;
};
export type OcrAttempt = { id?: string; engine: string; preprocessing: string; recognition: OcrRecognition | null; error: string | null; validation: 'accepted' | 'rejected' | null; semantic_validation?: SemanticValidation | null };
export type OcrCropResult = { image_reference: string; page: number | null; region_index: number | null; blank_index: number; recognition: OcrRecognition };
export type OcrRun = {
  id: string; scan_id: string; created_at: string; completed_at: string | null;
  result: { question_id: string; ocr_status: 'pending' | 'recognized' | 'validated' | 'needs_review'; image_reference: string[]; recognized_text: string | null; confidence: number | null; auto_grading_allowed: boolean; needs_human_review: boolean; grading_status: 'blocked' | 'ready'; attempts: OcrAttempt[] };
  crops: OcrCropResult[]; attempt_crops: OcrCropResult[][];
};
export type Element = Placement & { element_id: string; label: string; type: string };
export type Page = { page: number; width_mm: number; height_mm: number; elements: Element[]; content_bounds: Box };
export type Metadata = { pages: Page[] };
export type ExportFormat = 'pdf' | 'json' | 'zip';

export function newQuestion(kind: Kind): Question {
  return {
    id: crypto.randomUUID(), kind, number: '', title: '', score: 1,
    options: ['A', 'B', 'C', 'D'], option_ids: Array.from({ length: 4 }, () => crypto.randomUUID()),
    blanks: 1, reference_answers: [], width_mm: null, height_mm: 32, section_id: null,
  };
}

export async function request(path: string, method = 'GET', payload?: unknown, signal?: AbortSignal) {
  const response = await fetch(`/api${path}`, {
    method, signal,
    headers: payload === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  if (!response.ok) {
    const problem: { detail?: string | { loc: string[]; msg: string }[] } = await response.json().catch(() => ({}));
    const detail = problem.detail;
    throw new Error(typeof detail === 'string' ? detail : detail?.map(
      issue => `${issue.loc.slice(1).join(' / ')}: ${issue.msg}`,
    ).join('. ') || `Request failed (${response.status}).`);
  }
  return response;
}

export async function api<Data>(path: string, method?: string, payload?: unknown, signal?: AbortSignal): Promise<Data> {
  const response = await request(path, method, payload, signal);
  return response.status === 204 ? undefined as Data : response.json();
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}