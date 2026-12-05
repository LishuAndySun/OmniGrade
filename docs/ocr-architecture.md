# PaddleOCR-VL recognition

## Scan handoff

Layout metadata v1 uses normalized top-left rectangles, one-based pages, stable question IDs, and ordered blanks. OpenCV registers scan pages before the scanner writes subjective PNG crops. OCR consumes the persisted `ScanSession.subjective_crops` in their saved order. The original files remain available as recognition evidence. Legacy crop names without page/region metadata retain null identifiers.

## Runtime

`PaddleOcrEngine` lazily initializes `MlxRuntime` on the first recognition request. Existing callers can inject a predictor. The optional runtime loads the official `PaddlePaddle/PaddleOCR-VL-1.6` snapshot at revision `132c45f52c0a26ed5a6b2f6bd8e3985794cc27dd`, runs loading and generation in an explicit Metal GPU stream, and synchronizes before returning. BGR crops become RGB PIL images passed in a list. Text is stripped and confidence is null because generation provides no calibrated OCR confidence.

The model must already exist locally. Preflight checks require configuration, tokenizer, processor assets, and safetensors. Loading uses a local path with `local_files_only=True` and remote code disabled. MLX dependencies are deferred until status or recognition is requested. Missing models, dependencies, Metal access, and loading failures produce availability errors. The status endpoint checks local assets, dependencies, and Metal availability and reports whether weights have loaded. Failed initialization clears loaded state.

`requirements-ocr.txt` pins the primary runtime dependencies. `requirements-ocr.lock` records the complete tested Python 3.13 macOS arm64 environment, including application and test dependencies. Install the lock to reproduce this environment. Other operating systems can run the core application and injected engines.

## API and persistence

- `GET /api/ocr/status` reports preflight availability and lazy-load state.
- `POST /api/scans/{id}/ocr` recognizes all persisted subjective questions.
- `POST /api/scans/{id}/ocr/{question_id}` recognizes or manually reruns one question.
- `GET /api/scans/{id}/ocr?question_id=...` returns durable run history.

POST operations are synchronous explicit requests. Each question invocation creates an independent immutable run ID with timestamps, scan/question identity, ordered scan-relative image references, per-crop page/region/one-based blank identifiers, and attempt history. Crop text is joined with newlines in persisted order. Paths must resolve within the scan directory.

SQLite stores OCR runs in a separate collection. Recognition never writes scan grades. Each attempt is persisted before the next begins. In-process locks serialize model and orchestration access. Run one service process for this local GPU workflow. A process interruption can leave a pending run in history. An explicit rerun creates a new run while retaining that record.

## Retry and review

A run permits one initial attempt and three automatic retries. Failed predictions, unreadable crops, and empty text consume the budget. A multi-crop attempt succeeds when every crop succeeds. A failed multi-crop attempt retries the whole question. Each run persists immutable `attempt_crops` tuples aligned with its attempts, retaining successful crop recognitions before a later crop fails. `crops` holds the latest attempt's successful crops. Historical records default to empty `attempt_crops`. Successful assembled text enters Jev validation and reaches `validated` only after a valid verdict. Four failed attempts produce `needs_review`. Each manual rerun receives a new four-attempt budget and preserves prior runs. Original evidence and errors remain durable.

Jev validates assembled OCR text for apparent recognition anomalies. Its prompt distinguishes OCR reliability from answer correctness, opinions, and writing style. A strict JSON response supplies `verdict`, `confidence`, `reason`, and `anomalies`. A `valid` decision accepts the text with `validated` status. An `anomalous` decision consumes an attempt and triggers another OCR attempt within the same four-attempt budget. Request failures, timeouts, configuration errors, and invalid responses require human review and block automatic grading. Exhausting anomalous attempts has the same review outcome.

Every validation is associated with its OCR attempt and preserves the original recognition, decision details, request/response timestamps, and sanitized failures. Manual reruns create independent runs. Jev decisions never change manual or objective scores.

## Automatic grading and CSV versioning

The existing importer continues to accept legacy header-mapped CSV rows. A version 2 file declares `schema_version=2` on each row and binds every row to an existing question using `question_id`. Version 2 supports `reference_answer`, `rubric` (JSON criterion/points array), and `acceptable_answers`. The importer preserves raw source fields and rejects conflicts with saved grading configuration instead of silently replacing it. Legacy subjective rows without references remain valid and route to manual grading.

After OCR and Jev validation pass, objective questions continue through deterministic scoring and never call Haiku. A subjective answer reaches Haiku only when reference answers exist and rubric points cover the question maximum. Missing grading data, an absent Haiku configuration, API errors, invalid model output, or a low-confidence result remain in manual review. Haiku results append to `ScanSession.auto_grade_history`; they do not change the confirmed score total or overwrite manual grades. Manual grade revisions remain the authoritative score history.

Haiku uses an OpenAI ChatCompletions-compatible client configured by `backend/config/haiku.json` (copy `haiku.example.json`). The API key is resolved from the named environment variable and never returned to the UI. The connection and schema tests use mocked HTTP transports. See README for setup and CSV examples.

## Jev configuration and transport

The backend starts without Jev configuration. The Settings UI accepts the Base URL, model, and API key, verifies the live connection, and keeps the validator in process memory only. The API key is never written to disk or returned to the browser. Restarting the backend clears the validator; until reconfigured, subjective OCR is routed to human review. See the [README setup instructions](../README.md#jev-semantic-validation).

The client sends a Bearer-authenticated POST to `{base_url}/chat/completions`. Tests mock HTTP responses. Validation accepts strict JSON with supported verdicts and typed fields. Configuration and transport failures are surfaced through sanitized errors. Missing configuration persists an `invalid_configuration` validation outcome with guidance to use Jev settings. A context-local logging filter suppresses HTTPX and httpcore transport records during Jev requests and restores ordinary logging after each request. Validation records and API responses exclude the API key and Authorization header.

## Verification

The tested environment uses Python 3.13.16, mlx-vlm 0.8.3, mlx/metal 0.32.5, and transformers 5.26.0 on Apple M5 Pro. The official snapshot loaded successfully and generated `Hello world 123` from an English smoke-test image using Metal. Peak MLX memory for that run was approximately 2.590 GB. Two essay crop experiments returned empty text. Representative handwriting accuracy remains unverified.

Focused tests cover the GPU stream, local-only load options, RGB conversion, PIL image-list input, lazy reuse, normalization, retries, multi-page blank order, durable reopening, manual reruns, path containment, and grade isolation. See README for installation and explicit model provisioning.
