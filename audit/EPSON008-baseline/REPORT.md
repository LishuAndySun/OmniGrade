# OMR Accuracy Audit: EPSON008 baseline

> This historical baseline used incorrect corner registration. The [follow-up audit](../EPSON008-registration/REPORT.md) documents the cause, corrected readings, and same-image comparison.

## Provenance

- Source image: `EPSON008.JPG` (771100 bytes)
- Exam: `Test` (`5907e08df38d41b7ab5e0cedb70db844`)
- Template: `A4 three-column practice` (`a7d00687b7da4b9a899a94bcb1d0d0bf`)
- Detector: unchanged existing implementation; fill threshold 0.18, ambiguity margin 0.08
- Ground truth: not provided. `ground-truth.csv` intentionally leaves every answer unconfirmed.

## Baseline outcome

- Pages matched by registration: 1/1
- Objective questions in exam: 15
- Questions with a recognized single option: 2/15
- Blank outcomes: 10
- Multiple-mark outcomes: 3
- Complete answer-match rate, option accuracy, and misclassification rate: not measurable until ground truth is annotated.

## Diagnostic files

- Original input: `audit/EPSON008-baseline/EPSON008.JPG`
- Registered page: `audit/EPSON008-baseline/baseline/pages/1.png`
- Annotated diagnostic: `audit/EPSON008-baseline/baseline/pages/1-diagnostic.png`
- Per-question and per-option measurements: `audit/EPSON008-baseline/audit.json`
- Ground-truth annotation sheet: `audit/EPSON008-baseline/ground-truth.csv`

## Audit finding

The user confirmed that `Test` is the correct examination/template for this physical sheet. Registration
succeeded, and this audit uses that template; the earlier visual impression of a layout mismatch was
incorrect and is withdrawn.

The current detector measures the central 50% of each bubble. An exploratory same-image comparison
varied only the inset while keeping the fill threshold at 0.18. A 25% inset additionally selected question
4 option A (darkness 0.168) alongside D; a 10% inset detected question 12 option A but continued to miss
questions 1 and 3, whose visible marks remain below threshold. Thus simply enlarging the measurement ROI
is not a reliable improvement and can introduce extra selections. No detector change is retained.

The option contact sheet supports visible marks on several questions, but no human-confirmed labels have
been entered in `ground-truth.csv`. Do not interpret the visual inspection or exploratory A/B as an
accuracy metric. Template coordinate precision, mark segmentation, and choice-decision accuracy remain
unscored until per-question Ground Truth is confirmed.
