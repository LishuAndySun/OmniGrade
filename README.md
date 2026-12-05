# OmniGrade

OmniGrade creates printable answer sheets, scans completed sheets, and supports objective and written-answer grading. Examinations export as PDF, JSON, or a ZIP bundle with shared layout metadata.

## Install and run

Requires Python 3.11+ and Node.js 22.12+. From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
npm run build
.venv/bin/python -m uvicorn backend.api:local_app --factory --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. SQLite initializes on first start in `omni.sqlite3`; set `OMNIGRADE_DB` to choose another path. API documentation: `/docs`.

For frontend development, keep the backend running and start `npm run dev` in another terminal. Vite proxies `/api` to port 8000.

## Create and print an examination

1. Create an examination or load the practice example. Add student fields, question groups, scores, and questions in **Examination editor**. Use **Clear all questions** to remove every question.
2. In **Answer sheet designer**, set page orientation and spacing, then move or resize blocks. Import a roster using `ID,Name` columns. Under **Candidate QR**, choose either preprinted IDs and names or separate QR labels. Save the examination before printing.
3. Preview the sheet and set its status to **Draft**, **Ready**, or **Finished**. Ready and Finished exams validate the layout. Finished exams are grouped in a collapsed section on the examination list.
4. Export the PDF, JSON, or ZIP bundle. Print A4 PDFs at **Actual size / 100%**, with automatic scaling disabled.

## Scan and grade

Open **Scans & grading**, select an examination, and import one candidate's PDF, PNG, JPEG, or TIFF answer sheet per scan session. Pages are matched to the selected exam's layout. Objective answers are read from existing bubble coordinates; written answers are saved as crops. Review uncertain responses and save manual scores as needed.

Click **OCR & Mark** to process the selected scan's written answers through OCR, Jev validation, and grading. Eligible subjective answers are graded by Haiku; objective answers use deterministic scoring. Successful automatic scores appear in editable **Score** fields. Review or edit them, then choose **Save grading** to confirm. A saved teacher grade is not replaced by later automatic grading. Use **Retry Haiku grading** for an eligible failed attempt.

Upload one candidate per scan. Preprinted multi-candidate PDFs must be split before scanning. A decoded QR identifies a roster entry; use **Correct identity** to change it. If the QR is missing or unreadable, confirm the handwritten identity manually. OmniGrade never guesses an identity from an unreadable QR. The **QR readout** shows sampled crops and decode status.

For reliable registration, scan the unchanged A4 sheet at 100% with all four corner markers visible. Scan at 300 DPI when possible; 200 DPI or higher is recommended for QR decoding. Uploads are limited to 80 MB. Scan data and crops are stored beside the database in `<database>_scans`.

## Import answer keys

In **Examination editor → Questions**, choose **Import answer key CSV**. **Example CSV** provides sample rows; replace placeholder answers before applying. See [answer-key.all-formats.csv](examples/answer-key.all-formats.csv) and [answer-key.example.csv](examples/answer-key.example.csv).

CSV must be UTF-8 and include a question number (`question`, `题号`, `number`, or alias) and, for objective rows, an answer (`answer`, `答案`, or alias). Column order is flexible. Optional columns: `kind`, `score`, `blanks`, and `title`. Subjective-only imports may omit `answer` when `kind` is supplied. Quote fields containing commas or double quotes.

| Column | Use |
| --- | --- |
| `question` | Displayed question number; creates or updates a question. |
| `answer` | Objective answer labels, or subjective reference answer(s). Multiple-choice labels may be separated by `|`, comma, semicolon, slash, `、`, or space. Extra columns can hold additional labels, e.g. `11,A,C`. |
| `kind` | `single_choice`, `multiple_choice`, `fill_blank`, `short_answer`, `written`; Chinese aliases are supported. Optional for objective rows. |
| `score` | Maximum score (0–10000); new questions default to 1. |
| `blanks` | Number of fill-in blanks (1–20). |
| `title` | Question prompt (up to 400 characters). |

For subjective rows, specify `kind` and use `answer` for reference text. For fill-in questions, `|` separates answers by blank. Reference answers are shown during grading; they do not automatically award points. Existing question types and scoring rules are preserved. A question can be retyped only if it has no answer key or scoring rules. Preview the import, choose **Apply to draft**, then save.

### Version 2 CSV and automatic grading

Version 2 declares `schema_version=2` on every row and requires a stable `question_id`. Optional grading columns include `reference_answer`, `rubric` (JSON array of criteria and points), and pipe-separated `acceptable_answers`.

```csv
schema_version,question,question_id,kind,score,reference_answer,rubric,acceptable_answers
2,1,Q001,short_answer,4,"Photosynthesis stores light energy","[{""criterion"":""Explains energy storage"",""points"":4}]",Stores solar energy
```

Legacy CSV remains supported. Legacy subjective questions remain available for manual grading. New subjective questions use Haiku when reference answers and rubric points cover the maximum score; otherwise only that question requires manual grading. Objective questions continue through deterministic scoring. Automatic results are recorded without overwriting teacher grades.

Configure Jev and Haiku independently in **Settings → AI provider connections**. Each uses an OpenAI-compatible Base URL, model, and API key. Choose **Use Jev settings for both** to share one provider configuration. Keys are held in backend memory and are not saved or returned to the frontend; restart clears the connection settings.

Haiku can also be configured with `backend/config/haiku.json` or `OMNIGRADE_HAIKU_CONFIG`. Put only the environment variable name in `api_key_env`; supply the key through that environment variable. Without Haiku configuration, subjective responses require manual grading.

## Scoring and answer keys

Multiple-choice questions can use **Custom multiple-choice scoring**. Configure the answer key, default score, and ordered rules. Conditions within a rule use AND; the first matching rule wins. Scores must be between zero and the question maximum. Supported variables are `correct_selected_count`, `incorrect_selected_count`, `correct_option_count`, `selected_option_count`, `is_exact_match`, and `is_blank`.

The optional `question.scoring` object stores the policy. Evaluate a saved question with:

```sh
curl -X POST http://127.0.0.1:8000/api/exams/EXAM_ID/questions/QUESTION_ID/score \
  -H 'Content-Type: application/json' \
  -d '{"selected_options":["A","B"]}'
```

Single-choice questions may store an `answer_key` referencing a stable option ID. Renaming or reordering options retains IDs. A correct answer earns the maximum; an incorrect or blank answer earns zero. Missing keys return HTTP 409.

## Optional OCR model (Apple Silicon)

OCR uses PaddleOCR-VL with MLX Metal on Apple Silicon. The tested runtime is Python 3.13.16, mlx-vlm 0.8.3, mlx and mlx-metal 0.32.5, and transformers 5.26.0. Install the pinned runtime and explicitly download the model:

```sh
.venv/bin/python -m pip install -r requirements-ocr.lock
.venv/bin/hf download PaddlePaddle/PaddleOCR-VL-1.6 --revision 132c45f52c0a26ed5a6b2f6bd8e3985794cc27dd --include '*.json' '*.safetensors' '*.model' '*.jinja'
```

Requests use local assets and never download models. Set `OMNIGRADE_OCR_MODEL_PATH` to an existing model snapshot to override the default cache location. `OMNIGRADE_OCR_MAX_TOKENS` sets the generation limit (1–4096; default 1024). `HF_HUB_CACHE` and `HF_HOME` are supported.

The model and virtual environment used 3.101 GB in the tested setup. See [OCR architecture report](docs/ocr-architecture.md) for implementation details and limitations. This adapter requires Metal; core scanning and manual grading still work without it.

Check status and run OCR through the API:

```sh
curl http://127.0.0.1:8000/api/ocr/status
curl -X POST http://127.0.0.1:8000/api/scans/SCAN_ID/ocr/QUESTION_ID
curl -X POST http://127.0.0.1:8000/api/scans/SCAN_ID/ocr
curl http://127.0.0.1:8000/api/scans/SCAN_ID/ocr
```

OCR retains each run, image reference, and attempt. Jev checks recognition reliability, not answer correctness or quality. An anomalous verdict triggers another OCR attempt, up to four total. Jev failures or exhausted retries block automatic grading and require review. Configure Jev under **Settings**; credentials remain in memory until backend restart. The client uses Bearer authentication and validates strict JSON responses. For Kouri AI, use `https://api.kourichat.com/v1` or `https://api.kouri.chat/v1`.

Run a local OMR audit with `python -m tools.audit_omr --image <scan> --exam-id <id> --output <new-directory>`. It saves the source, detected corners, sampled bubbles, detector version, and review metrics. The detector is [OMRKit 2.3.1](https://github.com/duhanguler/omr/tree/v2.3.1) (MIT).

## Layout metadata

PDF and JSON exports share one layout. Metadata v1 includes examination and template IDs, page dimensions, registration markers, and elements. Rectangles use normalized coordinates from the top-left origin, with x increasing right and y increasing down. Question, field, and section elements have stable IDs. See [OCR architecture report](docs/ocr-architecture.md) for scan processing details.

## Development and verification

```sh
.venv/bin/python -m pytest -q
npm run build
npx playwright install chromium
npm run test:e2e
.venv/bin/python -m backend.example
```

The practice example contains 10 single-choice, 5 multiple-choice, 3 fill-in, and 2 written questions. Files: [exam](examples/practice.exam.json), [PDF](examples/practice.pdf), and [layout metadata](examples/practice.layout.json). Screenshots: [desktop](examples/designer-desktop.png) and [mobile](examples/designer-mobile.png). Set `OMNIGRADE_SCREENSHOTS=1` to regenerate screenshots in browser tests.

## Architecture and limitations

React and Radix Themes provide the UI; FastAPI serves the API. Pydantic validates records, SQLAlchemy stores them in SQLite, ReportLab renders vector PDFs, and PyMuPDF renders previews. PyMuPDF is AGPL or commercially licensed; review its terms before redistribution or hosting.

This is a local, single-user workspace without authentication or simultaneous editing. Scans must match the selected exam's page order and orientation; arbitrary rotation and unknown templates are not detected automatically. Missing corner markers, uncertain bubbles, and questionable scan quality require review. Cross-page question continuation and identity matching from handwritten fields are not automatic. Manual placements are tied to element IDs. Rare Chinese characters may be outside the embedded font's coverage.
