# OmniGrade

Phase 1 is a browser-based answer sheet generator. Create examinations, design printable A4 sheets, and export vector PDFs with matching layout metadata.

## Installation

Requires Python 3.11+ and Node.js 22.12+. From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
npm run build
.venv/bin/python -m uvicorn backend.api:local_app --factory --host 0.0.0.0 --port 8000
```

Open <http://127.0.0.1:8000>. SQLite initializes on first start. The default database is `omni.sqlite3` in the current directory. Set `OMNIGRADE_DB` to store it elsewhere. API documentation is available at `/docs`.

For frontend development, keep the backend running on port 8000 and run `npm run dev` in another terminal. Vite proxies `/api` to the backend.

## Workflow

1. Create an examination or load the bilingual practice example. Configure student fields, question groups, scores, and questions in **Examination editor**. Blank question numbers are assigned in display order, skipping numbers reserved by manual overrides. To remove every question from the current examination, select **Clear all questions** in **Questions**, confirm, and save the examination.
2. Open **Answer sheet designer**. Choose an orientation, columns, margins, and spacing. Drag a block to move it, or select it and drag the corner handle to resize it. The placement panel also accepts exact page and percentage values. Reset a manual block to let the engine place it automatically. Automatic blocks flow around manual placements and continue onto subsequent pages. In **Candidate QR**, choose **Preprint ID, name and QR** to generate one complete answer sheet per roster entry, or choose **Paste a printed QR label** to reserve a label box on page 1 and export a separate multi-page QR label PDF. Import a roster with `ID,Name` columns, save the examination, and print all PDFs at 100% scale. The first mode prints visible candidate ID and name beside the QR. The second mode requires cutting and attaching one label to the marked box.
   To add a candidate directly, enter **Student ID** and **Student Name** in **Candidate QR**, then select **Add candidate**. The entry joins the roster used for both preprinted sheets and QR label PDFs. Save the examination before scanning so OmniGrade can match the QR code to the roster.
3. Use **Preview** to see the rendered PDF page. Set **Status** in **Examination editor** to **Draft**, **Ready**, or **Finished** and save. Ready and Finished saves validate the layout. Finished is a status marker and the exam remains editable. Save template settings to the library to reuse them across examinations.
4. Export PDF, JSON, or the ZIP bundle. Print the PDF on A4 at **Actual size / 100%** with automatic scaling disabled to preserve physical dimensions.
5. Open **Scans & grading** and choose the examination to see its scan files or import a PDF, PNG, JPEG, or TIFF scan. Switching examinations closes the open scan; saved grades are retained. Each import creates a separate scan session. Pages are registered against the selected examination's existing layout markers; objective responses are measured from its bubble coordinates, and written responses are saved as page-specific crops. Review uncertain or unconfigured responses, enter subjective scores, then save grading.

Upload one candidate’s answer sheet per scan session. In preprint mode, split the exported PDF by candidate before uploading digital scans. QR codes contain a roster token, which OmniGrade resolves to the candidate ID and name saved with the examination. Open a scan in **Scans & grading → Candidate identity**. A matched QR displays the roster name and ID automatically. Use **Correct identity** to override a match. For sheets without a QR or with a missing, unknown, or conflicting code, the panel shows crops of the handwritten fields. Enter the name and candidate ID, then select **Confirm identity**. For older scans without field crops, use the saved page previews or download the original scan.

The QR is read from the original upload, not from the 8 px/mm registered page, because blur from printing and scanning leaves too few pixels per QR module at that scale. `QR readout` in **Candidate identity** shows the sampled QR crop for each page and whether it decoded, so an unreadable label is visible rather than silently guessed. The crop is also recorded in the scan `audit.json` and served as `candidate_qr_crops` in the scan session. An unreadable QR always keeps the identity `unconfirmed`; OmniGrade never assigns a candidate without a successful decode. Scans at 200 DPI or higher read reliably even with moderate blur, and 150 DPI works with sharp output; scan at 300 DPI for best results.

Scan sessions and their scores are stored in the existing SQLite records collection. Original uploads, registered pages, and crops are kept beside the database in an `<database>_scans` directory. Image and PDF uploads are limited to 80 MB. For reliable registration, scan the unchanged A4 answer sheet at 100% scale with all four printed corner markers visible. Registration checks corner position, solid fill, and expected marker size before reading objective answers. A clearly marked set on a multiple-choice question is scored using its configured rules. Multiple marks on a single-choice question and picks with insufficient separation remain for review.

Objective bubble detection uses the published [OMRKit 2.3.1](https://github.com/duhanguler/omr/tree/v2.3.1) hybrid detector (MIT, Duhan Guler and OMRKit Contributors). It reads the existing OmniGrade bubble centers and radii after page registration.

To capture a local OMR audit, run `python -m tools.audit_omr --image <scan> --exam-id <id> --output <new-directory>`. The capture preserves the source image, marks the detected corners and sampled bubble regions, and records the detector version, per-option fill ratio, darkness, ink density, combined score, and review reasons. After updating the backend, install the current requirements and restart Uvicorn before importing the original file again. Existing sessions keep their saved recognition and grades.

## Importing answer keys

In **Examination editor → Questions**, choose **Import answer key CSV** to create questions and set answer keys in one import. **Example CSV** includes placeholder answers for the current choice questions, or sample rows that create questions if the exam has no choice questions. Replace the placeholders with the real key. The checked-in [answer-key.all-formats.csv](examples/answer-key.all-formats.csv) covers every supported row format, and [answer-key.example.csv](examples/answer-key.example.csv) matches the built-in practice exam.

The file must be UTF-8 CSV with a question-number column (`question`, `题号`, `number`, or a supported alias) and an answer column (`answer`, `答案`, or a supported alias). Columns may be reordered. Optional `kind`, `score`, `blanks`, and `title` columns can appear in any order; subjective-only imports may omit `answer` when `kind` is present. A trailing dot after the question number is ignored. Quote fields that contain a comma or double quote.

| Column | Meaning |
| --- | --- |
| `question` | Displayed question number. Missing numbers are created, existing numbers are updated. |
| `answer` | Exact option label(s) for choice questions. One label for single choice; `\|`, `,`, `;`, `/`, `、`, or a space separate multiple-choice labels. Extra unnamed columns also carry answers (`11,A,C`). For subjective questions the same column carries the reference answer(s) the marker should compare against, joined with `\|` for one entry per blank. |
| `kind` | `single_choice`, `multiple_choice`, `fill_blank`, `short_answer`, `written`, or the Chinese equivalents `单选`/`多选`/`填空`/`简答`/`综合`. Optional for choice rows, inferred from the answer. |
| `score` | Maximum score, 0–10000. New questions default to 1 point. |
| `blanks` | Number of scoreable blanks, 1–20, for fill-in questions only. |
| `title` | Prompt shown in the grading workspace, up to 400 characters. Prompts only — never the answer. |

Objective rows fill in the answer. For a new number, one label creates a single-choice question, several labels create a multiple-choice question, and `Y`/`N` creates a yes/no question. Letter options default to `A–D` and extend up to the highest answer label, up to `L`. Custom option labels can only be imported onto existing questions. A `score` below an existing multiple-choice award is rejected so saved scoring rules stay valid.

Subjective rows name the type in `kind` and put the expected answer in `answer`, for example `11,A|B|C,fill_blank,6,3,Write one answer in each blank`. The `answer` cell is optional; leave it blank when the question has no fixed answer. For fill-in questions the `|` separator gives one entry per blank, so a three-blank question accepts at most three entries and a comma inside an answer needs no escaping because `,` is not a separator for subjective rows. Short-answer and written questions store a single reference answer or marking guide; longer text may be quoted, for example `12,"Photosynthesis converts light into chemical energy",short_answer,10,,Answer in two or three sentences`. These reference answers are shown to the marker during manual grading and never score anything automatically. Fill-in questions also carry `blanks`; short-answer and written questions carry `score` and `title`. Subjective rows update the score, blank count, prompt, and reference answers of an existing question of the same type; they never clear an existing answer key. A `kind` that differs from an existing question retypes it only while that question has no answer key and no scoring rules yet, so `1,B,multiple_choice` can turn a blank placeholder into a scored question; once a key exists, clear it first. Retyping to a choice type needs an answer in the row.

The preview lists each applied row, whether it creates or updates a question, the resulting options or blank count, points, and the key or reference answers. It lists rejected rows by CSV line number. Select **Apply to draft** to apply the valid rows, then **Save draft** to persist the examination. Existing question types, options, and scoring rules are preserved. When a multiple-choice question has no policy, the exact answer set earns full points and all other responses earn zero. Imported keys do not rescore existing scan sessions.

## Multiple-choice scoring

In **Examination editor**, enable **Custom multiple-choice scoring** on a multiple-choice question. Select the correct options, set the default score, then edit and reorder rules. Each rule must have at least one condition. Option renames carry the answer key forward, removed options leave the key, and switching question type clears the policy.

The optional `question.scoring` object is saved with the exam. For a question worth 3 points with an answer key of A, B, and C, use this policy:

```json
{
	"correct_options": ["A", "B", "C"],
	"default_score": 0,
	"rules": [
		{ "score": 3, "conditions": [{ "variable": "is_exact_match", "operator": "==", "value": true }] },
		{ "score": 1.5, "conditions": [
			{ "variable": "correct_selected_count", "operator": ">=", "value": 1 },
			{ "variable": "incorrect_selected_count", "operator": "==", "value": 0 }
		] }
	]
}
```

- `correct_selected_count`, `incorrect_selected_count`, `correct_option_count`, and `selected_option_count` accept nonnegative integer values and `==`, `!=`, `>`, `>=`, `<`, or `<=`.
- `is_exact_match` and `is_blank` accept Boolean values and `==` or `!=`. `is_blank` is true for an empty selection.
- The evaluator deduplicates selections and compares labels exactly, including case. A submitted label outside the key counts as incorrect, including an unknown label. The key must contain at least one unique label from the question's options.
- All conditions in a rule must pass (**AND**). The first matching rule wins, so place full credit before a partial-credit rule that can also match the full answer. With the policy above, `ABC` earns 3, `AB`, `AC`, `A`, and `BC` earn 1.5, and `ABD`, `AD`, `D`, and empty earn 0.
- The default applies when no rule matches, including an empty rules list. Every award and the default must fall between 0 and the question's maximum, inclusive.

For a saved exam, send `POST /api/exams/{exam_id}/questions/{question_id}/score` with `{"selected_options":["A","B"]}`. The response is `{"score":1.5,"matched_rule_index":1}`. The index is zero-based and is `null` for the default award. Backend callers can use the same `backend.scoring.evaluate` function for selections from any source. Legacy questions load with an absent or null policy and the endpoint returns HTTP 409 for them. Scoring policies are independent of printable PDF and layout metadata exports.

## Single-choice answer keys

Single-choice questions use an optional `answer_key` referencing one stable option ID. `option_ids` aligns by position with `options`; IDs are retained when an option is renamed or reordered. Existing questions without IDs or a key remain valid and editable. For example:

```json
{
	"options": ["A", "B", "C"],
	"option_ids": ["choice-1", "choice-2", "choice-3"],
	"answer_key": { "correct_option_id": "choice-2" }
}
```

A correct submitted option earns the question's full maximum score; an incorrect or blank response earns zero. A question without a configured key returns HTTP 409 with a configuration message instead of being treated as an incorrect response. Key references to missing options and keys on incompatible question types are rejected during validation. The existing `scoring.correct_options` format and multiple-choice rule behavior are unchanged. Answer keys are exam question data, so layout templates do not replace them; exam copies retain the question data.

## Layout metadata v1

An export bundle computes the PDF and JSON from the same layout. The JSON includes `version`, `coordinate_system`, `examination_id`, `template_id`, `paper`, `orientation`, and `pages`.

- Each page has a one-based `page`, `width_mm`, `height_mm`, `content_bounds`, `registration_markers`, and `elements`.
- Rectangles use normalized `x`, `y`, `width`, and `height`. The origin is the top left. The x-axis points right and the y-axis points down. Multiply horizontal values by the page width and vertical values by the page height to recover physical units.
- Every page has four filled 4 mm registration squares, each offset 6 mm from its adjacent edges. Marker IDs identify their corners.
- Elements carry a stable `element_id` prefixed with `question:`, `field:`, or `section:`. Question entries also carry `number` and `score`. Choice entries provide `options` and labeled `bubbles`. Fill-in entries provide `blanks`. Student fields and writing blocks provide `answer_area`.

## Architecture

React and Radix Themes provide the editor. FastAPI exposes exam, template, layout, preview, and export endpoints. Pydantic validates examination and template records, and SQLAlchemy stores them as structured JSON in SQLite. Question records carry content and sizing preferences. Template records carry manual page placements. The layout engine computes their printable geometry in millimeters. ReportLab renders the vector PDF and PyMuPDF rasterizes the PDF for the live preview. PyMuPDF is available under AGPL or a commercial license. Review its terms before redistributing or hosting OmniGrade.

## Verification and examples

```sh
.venv/bin/python -m pytest -q
npm run build
npx playwright install chromium
npm run test:e2e
.venv/bin/python -m backend.example
```

The practice example has 10 single-choice questions, 5 multiple-choice questions, 3 fill-in questions, and 2 written questions. The generated [examination](examples/practice.exam.json), [PDF](examples/practice.pdf), and [metadata](examples/practice.layout.json) are included.

See the designer on [desktop](examples/designer-desktop.png) and [mobile](examples/designer-mobile.png). Set `OMNIGRADE_SCREENSHOTS=1` when running browser tests to regenerate the images.

## Known limitations

- This release runs as a local single-user workspace. It has no authentication or simultaneous editing support.
- Scan registration currently expects the pages and orientation of the selected examination. It does not automatically classify an unknown template or detect arbitrary page rotations. Pages without four detectable corner markers, and pages beyond the selected layout, are left unmatched for review.
- OMR compares each bubble with its local background and uses confidence thresholds for review. Scan quality, pen/pencil type, skew, shadows, and marks outside bubble interiors can require manual review; this first release is not a validated high-stakes scoring system.
- Multi-page files are matched in page order. Cross-page question continuation and identity matching from student fields are not automatic; review the session before accepting scores.
- Manual placements use element IDs. Applying a template to an unrelated exam reuses its page settings and any placements with matching IDs. Other blocks use automatic layout.
- A block must fit on one page. If a manual move or resize produces an invalid layout, the designer shows a validation error and keeps the last successful preview until the placement is corrected or reset.
- The embedded font covers common Chinese glyphs. Rare characters outside its coverage may require a different font.
