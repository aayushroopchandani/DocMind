# Data Analysis Agent: known problems

Checked on 23 December 2026 at commit `5ac7153`, first with a scripted AI and
then with real Gemini models. [remaining.md](../remaining.md) is mostly about
Edit mode and covers none of these problems.

**In short:** P1 to P23 are fixed, and so are P31 to P38, P43 and P45. With real Gemini, the agent
got all 16 [data questions](#the-20-test-questions) right, nine times in a row. Sales
land in the right month, "5 million" is 5000000, and a top 3 has 3 rows. A Total row, an
empty row or a word such as `pending` no longer spoils an answer. If the agent has to
guess or leaves something out, the panel says so. A short sentence above the table says
what it shows, and a chart under it shows it when that helps: bars or a line, and on
request an area, a pie, a scatter chart or a histogram. Every row of a result can be
opened or downloaded, and a follow-up such as "now only North" builds on the question
before it.

**Still missing:** PDFs in [step 4](#step-4-pdfs), and box plots, heatmaps and the charts
that need Python ([P48](#p48-box-plots-heatmaps-and-charts-that-need-python)).
[Step 3](#step-3-sentences-charts-and-the-full-result) is built, but two checks with real
Gemini are still open: follow-up questions, and the 16 data questions for the whole step
([P23](#p23-the-full-result)). Three problems are open as well: the notes that Gemini
writes on a plan card can be wrong
([P44](#p44-geminis-notes-on-the-plan-card-can-be-wrong)), every message of the page shows
twice ([P46](#p46-messages-show-twice)), and an average can lose its decimals
([P47](#p47-an-average-can-lose-its-decimals)).

Each problem is marked **Tested** (seen happening) or **Read** (found in the
code, not run).

---

## Checklist

Work from top to bottom. Tick a box when the problem is fixed and has a test.

**Step 1: stops every answer**

- [x] [P1. The main Gemini model is gone](#p1-the-main-gemini-model-is-gone)
- [x] [P2. The backend freezes while planning](#p2-the-backend-freezes-while-planning)
- [x] [P3. Calculations crash on the MongoDB id](#p3-calculations-crash-on-the-mongodb-id)
- [x] [P4. Sorted results are rejected](#p4-sorted-results-are-rejected)
- [x] [P5. Numbers come back blank](#p5-numbers-come-back-blank)
- [x] [P6. Plans with a written answer finish with nothing](#p6-plans-with-a-written-answer-finish-with-nothing)

**Step 2: wrong or missing answers**

- [x] [P7. Normal wording is rejected](#p7-normal-wording-is-rejected)
- [x] [P8. A suggested write blocks the whole answer](#p8-a-suggested-write-blocks-the-whole-answer)
- [x] [P31. Dates are read wrong](#p31-dates-are-read-wrong)
- [x] [P33. A Total row counts twice](#p33-a-total-row-counts-twice)
- [x] [P34. Rows below an empty row are ignored](#p34-rows-below-an-empty-row-are-ignored)
- [x] [P32. One odd cell stops the whole sheet](#p32-one-odd-cell-stops-the-whole-sheet)
- [x] [P9. Identical rows are deleted](#p9-identical-rows-are-deleted)
- [x] [P10. One selected cell replaces the whole table](#p10-one-selected-cell-replaces-the-whole-table)
- [x] [P11. A busy AI service looks like a bad question](#p11-a-busy-ai-service-looks-like-a-bad-question)
- [x] [P12. Slow questions start over](#p12-slow-questions-start-over)
- [x] [P13. The Approve button is refused](#p13-the-approve-button-is-refused)
- [x] [P14. Approved plans never start](#p14-approved-plans-never-start)
- [x] [P15. Repeated calculations show no table](#p15-repeated-calculations-show-no-table)
- [x] [P16. Trying again after a failure crashes](#p16-trying-again-after-a-failure-crashes)
- [x] [P17. The agent never says what it needs](#p17-the-agent-never-says-what-it-needs)
- [x] [P18. The suggestion buttons don't work](#p18-the-suggestion-buttons-dont-work)
- [x] [P19. Failed runs say "Completed"](#p19-failed-runs-say-completed)
- [x] [P20. The page opens without signing in](#p20-the-page-opens-without-signing-in)
- [x] [P35. "5 million" counts as 5](#p35-5-million-counts-as-5)
- [x] [P36. European numbers in a CSV file](#p36-european-numbers-in-a-csv-file)
- [x] [P37. "Top 3" shows every row](#p37-top-3-shows-every-row)
- [x] [P38. Order numbers show as "[redacted]"](#p38-order-numbers-show-as-redacted)
- [x] [P43. A second question about the same sheet is refused](#p43-a-second-question-about-the-same-sheet-is-refused)
- [ ] [P44. Gemini's notes on the plan card can be wrong](#p44-geminis-notes-on-the-plan-card-can-be-wrong)
- [ ] [P46. Messages show twice](#p46-messages-show-twice)
- [ ] [P47. An average can lose its decimals](#p47-an-average-can-lose-its-decimals)

**Step 3: sentences, charts and the full result**

- [x] [P21. Written answers](#p21-written-answers)
- [x] [P22. Charts](#p22-charts)
- [x] [P23. The full result](#p23-the-full-result)

**Step 4: PDFs**

- [ ] [P24. PDF tables are never extracted](#p24-pdf-tables-are-never-extracted)
- [ ] [P25. Docling isn't installed](#p25-docling-isnt-installed)
- [ ] [P26. A fifth PDF is refused](#p26-a-fifth-pdf-is-refused)
- [ ] [P27. One source per question](#p27-one-source-per-question)
- [ ] [P39. European numbers in a PDF](#p39-european-numbers-in-a-pdf)

**Setup**

- [ ] [P28. The backend won't start without an index update](#p28-the-backend-wont-start-without-an-index-update)
- [ ] [P29. Library versions aren't fixed](#p29-library-versions-arent-fixed)

**PDF chat**

- [ ] [P30. PDFs without an outline can't be summarised](#p30-pdfs-without-an-outline-cant-be-summarised)

**Later: more chart types**

- [x] [P45. More chart types](#p45-more-chart-types)
- [ ] [P48. Box plots, heatmaps and charts that need Python](#p48-box-plots-heatmaps-and-charts-that-need-python)

**Later: the AI model** (once steps 3 and 4 are done)

- [ ] [P40. Which AI model to use](#p40-which-ai-model-to-use)
- [ ] [P41. Every question pays for the same text](#p41-every-question-pays-for-the-same-text)
- [ ] [P42. An "Explain this" button](#p42-an-explain-this-button)

After that: Excel and PDF in one question, then Edit mode and the rest of
[remaining.md](../remaining.md).

---

## Step 1: stops every answer

### P1. The main Gemini model is gone

**Fixed** on 23 December 2026. This affected the whole app, not just the agent.

- **What happened:** OpenRouter retired `google/gemini-2.5-flash`. PDF chat
  answers, topic quizzes, PDF summaries and the agent's planning all failed.
- **What changed:** all four now use one setting, `main_llm_model` in
  [`settings.py:60`](../backend/config/settings.py#L60). It is
  `google/gemini-3.5-flash-lite`. To change it, set `MAIN_LLM_MODEL` in
  `backend/.env`. `SUMMARY_MODEL` and `DATA_ANALYSIS_PLANNER_MODEL` can still name
  a separate model. Since P11, the steps that work out what a question means use it
  too.
- **Checked with real Gemini:** on a made-up 3-page PDF, the old code failed all 5
  requests. The new code answered the questions, made a quiz and wrote a summary,
  all with the right facts. On a 104-page report, 2 facts were right, and it said
  so when the answer wasn't there. The agent's planning step also gave a valid
  plan, but only with P2 worked around.
- **Tests:** [`test_llm_models.py`](../backend/tests/test_llm_models.py). To see
  whether every model still exists, run this from `backend/` now and then. It's
  free:

```bash
CHECK_LIVE_MODELS=1 .venv/bin/python -m unittest tests.test_llm_models
```

Two replacements were compared on the agent's 16 data questions:

| | `gemini-3.5-flash-lite` | `gemini-3.8-flash` |
| --- | --- | --- |
| Right, before fixing P8 | 8 | 14 |
| Right, with P7 and P8 fixed | 16 | Not tested |
| Time to plan | About 3 seconds | About 13 seconds, once 52 |
| Cost per plan | About $0.005 | About $0.018 |

The other 2 questions for `gemini-3.8-flash` weren't wrong. One hit the rate limit
in P11, and one was still running when the test stopped.

### P2. The backend freezes while planning

**Fixed** on 23 December 2026.

- **What happened:** any question that reached planning used a full CPU core and
  more and more memory. The backend stopped answering every request until it was
  restarted.
- **Why:** before it contacted the AI, LangChain unfolded the whole plan format.
  The format refers to itself in many places, so that takes about 62 trillion
  steps.
- **What changed:** `JsonPlanner` in [`planner.py:275`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L275)
  asks the model for JSON directly. `PlanProposal` still checks every reply and
  refuses a bad one.

### P3. Calculations crash on the MongoDB id

**Fixed** on 23 December 2026.

- **What happened:** the run failed with "The data-analysis pipeline could not
  complete."
- **Why:** MongoDB adds an `_id` field to every record, but `AnalysisExecution`
  refuses unknown fields.
- **What changed:** every read in [`executions.py`](../backend/scripts/data_analysis_agent/runtime/repositories/executions.py#L171)
  leaves `_id` out. `patches.py` and `reservations.py`, which Edit mode needs, had
  the same mistake and got the same fix.

### P4. Sorted results are rejected

**Fixed** on 23 December 2026.

- **What happened:** every "X by Y" answer failed with "the worker's content hash
  does not match the published bytes", even though its numbers were right.
- **Why:** the result was fingerprinted before it was saved. Polars counts a "this
  column is sorted" note in the fingerprint, and saving the file drops that note.
- **What changed:** [`engine.py:79`](../backend/scripts/data_analysis_agent/runtime/execution/native/engine.py#L79)
  saves the file first and then fingerprints what it reads back. A changed file is
  still caught.

### P5. Numbers come back blank

**Fixed** on 23 December 2026.

- **What happened:** the run said it succeeded, but every total and average was
  empty. This hit any sheet that needs cleaning, such as one with a month column,
  an empty cell or values like `$1,200`.
- **Why:** cleaning writes numbers as text, and the next step read that text as
  empty.
- **What changed:** [`staging.py:87`](../backend/scripts/data_analysis_agent/runtime/execution/native/staging.py#L87)
  turns that text back into a number. If it can't, the run stops and names the
  column instead of leaving a blank. Only a cell that the panel names
  ([P32](#p32-one-odd-cell-stops-the-whole-sheet)) counts as empty.
- **Fixed as well:** Yes/No columns came back blank, and so did text with a unit in
  it, such as "10%, BOGO, free". An empty column with a header stopped every
  question about the sheet.

### P6. Plans with a written answer finish with nothing

**Fixed** on 23 December 2026.

- **What happened:** the run ended as "succeeded" with no table and no text.
- **Why:** the plan used `compose_response`, a step that nothing can run yet.
- **What changed:** Gemini is only offered steps that can run. The step is gone
  from [`capabilities.py:15`](../backend/scripts/data_analysis_agent/runtime/models/capabilities.py#L15)
  and hidden in [`planner.py:207`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L207).
  [P21](#p21-written-answers) adds the sentences with normal code instead.

### Tests and results for P2 to P6

**Tests:** [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py)
has tests for every problem that fail on the old code. The last one sends "Show
sales by region" through the whole backend, on a sheet with a date column. It uses
the real planner setup and a real MongoDB, with a scripted AI and uploaded files
kept in memory. The tests start a temporary MongoDB by themselves. Without `mongod`
on the computer, the ones that need it are skipped.

**Checked with real Gemini:** a made-up sheet with 36 rows, real dates, a missing
number and an empty column. The question in the real page used 6 rows. Every number
was compared with a separate calculation.

| Question | Asked | Result |
| --- | --- | --- |
| Show sales by region | 6 times | 3 right, 3 stopped by P8 |
| Which region has the highest sales? | 3 times, once in the real page | 3 right |
| What are the sales in the North region? | Twice | 2 right |
| Compare sales and cost for each region | Twice | 1 right, 1 stopped by P8 |
| Plot sales per region | Twice | 1 right, 1 stopped by P8 |
| What is the average price per product? | Twice | 1 stopped by P7, 1 by P8 |
| Total units sold per product | Twice | 2 stopped by P7 |
| Show the monthly sales trend | Twice | 1 with wrong dates, 1 stopped, both by P31 |

**Step 1 is done:** "Show sales by region" gives the right totals with a real Gemini
model on a sheet with a date column, and one automated test runs that whole path.
P7, P8 and P31, which stopped some of these, are fixed now.

---

## Step 2: wrong or missing answers

### P7. Normal wording is rejected

**Fixed** on 23 December 2026.

- **What happened:** "What is the total sales by region?" stopped if the column is
  called "Sales".
- **Why:** fixed word rules turned "total sales" into a column that must exist,
  whatever the AI said.
- **What changed:** for a question about the open sheet, the planner now gets the
  question and the real columns, and decides itself ([`sources.py`](../backend/scripts/data_analysis_agent/analysis/services/sources.py)).
  If the sheet doesn't hold the answer, it says what is missing. It looks at the
  columns twice before it gives up, because Gemini sometimes claimed that a column was
  missing when it was there.
- **Fixed as well:** a sheet with several tables or loose notes, and "profit margin per
  region". Gemini's plan for the margin was refused twice, and it averaged the margins
  of single rows instead of dividing the totals.
- **Tests:** `NormalWordingTests` and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P8. A suggested write blocks the whole answer

**Fixed** on 23 December 2026.

- **What happened:** Ask is the page's default mode. If the AI added "write this to the
  sheet" to a good plan, the whole answer was refused.
- **What changed:** Ask and Analyse mode drop the suggested write and keep the
  calculation ([`canonicalization.py`](../backend/scripts/data_analysis_agent/runtime/planning/canonicalization.py)). If
  the question itself asked for a write, the user hears that the sheet didn't change.
- **Tests:** `SuggestedWriteTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P31. Dates are read wrong

**Fixed** on 24 December 2026, and checked by clicking in the real page.

- **What happened:** on a sheet with dates in 2025, "Show the monthly sales trend" gave
  months in 2095. Some sales landed in the wrong month, so February was 466.00 instead of
  511.50. A date stored as text, such as `2025-01-05`, became just `2025`.
- **Why:** a sheet stores a date as the number of days since 1900, but the engine counted
  from 1970. For text, the rule that looks for a year ran before the one for full dates.
- **What changed:** dates are read when the sheet arrives
  ([`sheet_dates.py`](../backend/scripts/data_analysis_agent/runtime/services/sheet_dates.py)):
  date cells, formulas and the usual ways to write a date as text. Months across the top
  of a sheet work too. Results are labelled "Jan 2025" or "2025 Q1", so the same month of
  two years stays apart.
- **5 January or 1 May?** `05/01/2025` can be both. The other dates in the column decide.
  If they don't, the language of the browser does, and the panel says how the date was
  read. If your language puts the day first, you can type dates that way now
  ([`day-first-plugin.ts`](../frontend/my-app/lib/data-analysis/sheet/day-first-plugin.ts)).
- **Fixed as well:** in America, the page showed every date one day early. In Excel files
  from old Macs, every date was four years early.
- **Checked with real Gemini:** the monthly trend was right for 8 of 8 ways to store a
  date. Of the first 6, none was right before. Totals per quarter and weekday, for one
  month and between two dates were right too.
- **Good to know:**
  - The time of day is left out.
  - "What were the sales in January?" adds up the Januaries of all years in the sheet.
  - The spreadsheet itself still reads **pasted** dates with the month first, so
    `=MONTH(A2)` can be wrong there. The agent corrects such dates if the column shows
    what was meant.
- **Tests:** [`test_data_analysis_sheet_dates.py`](../backend/tests/test_data_analysis_sheet_dates.py),
  `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py)
  and `npm run verify:sheet-dates` in `frontend/my-app`.

### P33. A Total row counts twice

**Fixed** on 23 December 2026.

- **What happened:** eight sales add up to 715, with a "Total" row of 715 right under
  them. "What is the total of all sales?" gave 1430, and "Show sales by region" listed
  "Total" as a region.
- **What changed:** a row that only repeats what other rows add up to is left out when
  the sheet arrives, and the panel says so ([`sheet_tables.py`](../backend/scripts/data_analysis_agent/runtime/services/sheet_tables.py)). It is
  recognised by its name ("Total North") together with the numbers above it, or by a
  formula such as `=SUM(B2:B9)`. A product called "Total Care" stays. If the question
  asks for a subtotal, such as "What are the total assets?", nothing is left out.
- **Checked with real Gemini:** 715, and four regions without "Total". Subtotals per
  region, totals made with a formula and amounts stored as text (`$1,230`) were right
  too.
- **Tests:** `TotalRowTests` in [`test_data_analysis_sheet_tables.py`](../backend/tests/test_data_analysis_sheet_tables.py)
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P34. Rows below an empty row are ignored

**Fixed** on 23 December 2026.

- **What happened:** with an empty row in the middle of the table, only the rows above it
  counted. North was 100 instead of 230.
- **What changed:** the rows below it are joined to the table if they look like more of
  the same: the same columns with the same kinds of values ([`sheet_tables.py`](../backend/scripts/data_analysis_agent/runtime/services/sheet_tables.py)).
  If that isn't certain, such as "Target 500" under a list of sales, they stay out and
  the panel says so. A second table with its own column names stays a table of its own.
- **Checked with real Gemini**, and in the real page with an empty row and a Total row
  in one sheet: North 230.
- **Tests:** `EmptyRowTests` in [`test_data_analysis_sheet_tables.py`](../backend/tests/test_data_analysis_sheet_tables.py)
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P32. One odd cell stops the whole sheet

**Fixed** on 24 December 2026.

- **What happened:** one `pending`, `#DIV/0!` or `TBD` stopped every question about the
  sheet, even when the question didn't need that column, and the message didn't say where
  to look. A column of 20-digit IDs stopped them too. Some values also changed without a
  warning: the zip code `02104` lost its zero, and "Maybe" in a Yes/No column could count
  as No.
- **What changed:** the question decides how a column is read ([`column_use.py`](../backend/scripts/data_analysis_agent/runtime/planning/column_use.py)).
  - **In a calculation**, an odd cell counts as empty and the panel names it: "pending" in
    C5 isn't a number, so it counts as an empty cell.
  - **In a list or a group**, every value stays as you wrote it. Room "Lobby" keeps its
    own total, and "Which sales are still pending?" gets an answer.
  - **Codes** such as `02104`, long IDs and phone numbers are never read as numbers.
- **Not as planned:** the first idea was to stop when the question needs that column.
  Now it answers and names the cell, so you can decide if that cell matters.
- **Fixed as well:**
  - Plans that look for the highest or lowest value of a group always failed.
  - A month without any sales stopped a sheet with the months across the top.
  - Rows below an empty row didn't count if one of them had an odd cell.
  - Rooms 2, 10 and "14a" now stay in that order, as in a spreadsheet.
- **Checked with real Gemini:** 39 questions about sheets with odd cells. Every total,
  average, list and count was right. Before the fix, only 4 of the first 18 were. Questions
  about the highest sales had the right row on top, but showed the others too, which is
  fixed since [P37](#p37-top-3-shows-every-row). In the real page, a sheet with `pending`,
  `#DIV/0!`, "Lobby" and an empty row gave the right totals.
- **Good to know:** in a sheet, more than half of the cells decide if a column holds
  numbers, dates or yes/no. In a PDF, at least 90% have to agree.
- **Tests:** [`test_data_analysis_odd_cells.py`](../backend/tests/test_data_analysis_odd_cells.py),
  `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py)
  and `npm run verify:analyst-panel` in `frontend/my-app`.

### P9. Identical rows are deleted

**Fixed** on 23 December 2026.

- **What happened:** two North sales of 100 and one South sale of 50 gave North = 100.
  The right answer is 200.
- **What changed:** every row of a sheet with data in it counts, and the user hears it
  if some are identical ([`shape.py`](../backend/scripts/data_analysis_agent/analysis/services/profiling/shape.py)). A
  product called "Note 10" was taken for a footnote and left out. That is fixed too.
  Tables from PDFs are cleaned as before.
- **Checked with real Gemini:** North 200 and South 50. Asked "without duplicate rows",
  it gave 100 and 50, but that was luck: the plan kept one row per region. The planner
  now has a rule to remove copies of whole rows first. All 20 tries since then were
  right.
- **Tests:** `RepeatedRowTests` and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P10. One selected cell replaces the whole table

**Fixed** on 23 December 2026, and checked by clicking in the real page.

- **What happened:** after clicking a cell, the agent received only that cell.
- **What changed:** a single cell now counts as "nothing selected", so the whole table
  is sent ([`range-label.ts`](../frontend/my-app/lib/data-analysis/range-label.ts)).
  "Using:" above the question box shows the picked cells or "Whole sheet".
- **Test:** `npm run verify:picked-range` in `frontend/my-app`.

### P11. A busy AI service looks like a bad question

**Fixed** on 23 December 2026.

- **What happened:** when OpenRouter refused a call as "temporarily rate-limited", the
  agent guessed what the question meant and stopped with a confusing message. This hit
  6 of 84 calls to `gemini-2.5-flash-lite`.
- **What changed:** every step of the agent now repeats a refused call after 1, 2, 4 and
  8 seconds ([`ai_service.py`](../backend/scripts/data_analysis_agent/ai_service.py)). If that doesn't help, the run stops with "The AI
  service is busy right now. Please try again in a minute." and a "Try again" button. A
  retired model or a wrong key is reported right away. To wait longer or shorter, set
  `ANALYSIS_AI_BUSY_WAIT_SECONDS` in `backend/.env`.
- **Checked in the real page:** with the AI service switched off, the message came after
  about 40 seconds. With the service back on, "Try again" gave the answer.
- **Tests:** [`test_data_analysis_ai_service.py`](../backend/tests/test_data_analysis_ai_service.py) and
  `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P12. Slow questions start over

**Fixed** on 23 December 2026.

- **What happened:** the worker renews its claim on a question every 20 seconds. If the
  calculation was running at that moment, the question started again from the beginning.
- **What changed:** the worker keeps its claim until the calculation ends
  ([`worker.py`](../backend/scripts/data_analysis_agent/runtime/services/worker.py)).
- **Test:** `test_a_slow_calculation_does_not_start_over` in
  [`test_data_analysis_phase9_lifecycle.py`](../backend/tests/test_data_analysis_phase9_lifecycle.py).

### P13. The Approve button is refused

**Fixed** on 23 December 2026.

- **What happened:** Approve replied "workbook changed after plan generation", even when
  nothing had changed.
- **Why:** the page always sent the sheet's version. The backend only expects it for
  plans that write to the sheet.
- **What changed:** the page only sends it for those plans ([`plan-approval.ts`](../frontend/my-app/lib/data-analysis/plan-approval.ts)).
- **Checked in the real page** with real Gemini: a plan with four assumptions waited for
  approval. After a click on Approve, the right table appeared a few seconds later.
- **Test:** `npm run verify:analyst-panel` in `frontend/my-app`.

### P14. Approved plans never start

**Fixed** on 23 December 2026.

- **What happened:** after approval, the run just waited until it expired, 2 hours after
  it was created.
- **Why:** approval put the run in a queue that no worker looked at.
- **What changed:** a worker picks it up and calculates the approved plan, without asking
  the AI again ([`worker.py`](../backend/scripts/data_analysis_agent/runtime/services/worker.py)).
- **Edit mode:** nothing can change the sheet yet. Until then, Edit mode shows its result
  in the panel and says that the sheet didn't change, instead of waiting forever.
- **Tests:** `ApprovalAdmissionLifecycleTests` in [`test_data_analysis_phase9_lifecycle.py`](../backend/tests/test_data_analysis_phase9_lifecycle.py)
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P15. Repeated calculations show no table

**Fixed** on 23 December 2026, and checked in the real page.

- **What happened:** a second question that needs the same calculation said "Complete ·
  Reused", but no result appeared.
- **Why:** the saved result belonged to the first run, and the page asked for it with the
  second run's ID.
- **What changed:** each run knows which result it shows, also when it reuses one
  ([`execution_reader.py`](../backend/scripts/data_analysis_agent/runtime/services/execution_reader.py)).
- **Tests:** `test_a_repeated_question_shows_its_table` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py)
  and [`test_data_analysis_phase9_execution_api.py`](../backend/tests/test_data_analysis_phase9_execution_api.py).

### P16. Trying again after a failure crashes

**Fixed** on 23 December 2026.

- **What happened:** once a calculation had failed, asking the same thing about the same
  data always ended in a general error.
- **Why:** the status went back to "running" but the old `finished_at` stayed, and the
  record isn't allowed to have both.
- **What changed:** every new attempt starts with a clean record ([`executions.py`](../backend/scripts/data_analysis_agent/runtime/repositories/executions.py)).
- **Test:** `test_a_calculation_can_start_again_after_a_failure` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P17. The agent never says what it needs

**Fixed** on 23 December 2026, and checked in the real page.

- **What happened:** when the agent needed more detail, the status bar said "Waiting for
  approval". The page didn't show what was missing, and there was no way to reply.
- **What changed:** one card shows the question, its status and the reason
  ([`run-status-card.tsx`](../frontend/my-app/components/data-analysis/analyst/run-status-card.tsx)). "Edit question" puts the
  question back in the box. The reasons are in plain words and often give an example
  with the user's own columns, such as "Show total Sales by Region".
- **Fixed as well:** technical texts such as "The evidence-preparation pipeline stopped
  without a supported final decision", and false alarms. A good plan was refused for a
  small slip, such as a stray space or dash, a missing title, or a typo in a write that
  Ask mode leaves out anyway. "Nothing is missing" also counted as a question that can't
  be answered.
- **Tests:** `npm run verify:analyst-panel` in `frontend/my-app`,
  [`test_data_analysis_phase8_planning.py`](../backend/tests/test_data_analysis_phase8_planning.py) and
  [`test_data_analysis_phase7_runtime_adapter.py`](../backend/tests/test_data_analysis_phase7_runtime_adapter.py).

### P18. The suggestion buttons don't work

**Fixed** on 23 December 2026.

- **What happened:** "Summarise this sheet", "Find missing values", "Create a formula" and
  "Compare selected columns" all stopped without an answer.
- **What changed:** the buttons are now made from the open sheet, such as "Show Sales by
  Region" ([`suggestions.ts`](../frontend/my-app/lib/data-analysis/suggestions.ts)). "Find missing values" says "No missing
  values were found." when the sheet is complete. A sheet without column names gets a
  hint instead of buttons.
- **PDFs:** the four PDF buttons are gone. None of them worked with real Gemini (see
  [P24](#p24-pdf-tables-are-never-extracted)), so the panel says that PDFs don't work there
  yet and links to PDF chat.
- **Checked with real Gemini:** every kind of suggestion gave the right answer.
- **Tests:** `npm run verify:analyst-panel` in `frontend/my-app`
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P19. Failed runs say "Completed"

**Fixed** on 23 December 2026, and checked in the real page.

- **What happened:** a failed run showed a card titled "Completed" above the real error.
  An older failed run from the history showed no error at all.
- **What changed:** the card takes its title and its reason from the saved run, so a run
  from the history looks the same ([`run-status.ts`](../frontend/my-app/lib/data-analysis/run-status.ts)).
- **Test:** `npm run verify:analyst-panel` in `frontend/my-app`.

### P20. The page opens without signing in

**Fixed** on 23 December 2026, and checked in the browser.

- **What happened:** `/data-analysis` opened for everyone, and then every question failed
  with a small "Unauthorized" message.
- **What changed:** the page asks visitors to sign in first ([`proxy.ts`](../frontend/my-app/proxy.ts)).
- **Test:** `npm run verify:signed-in-pages` in `frontend/my-app`.

### P35. "5 million" counts as 5

**Fixed** on 24 December 2026.

- **What happened:** the agent skipped words and signs next to a number. "5 million"
  counted as 5, and "€200" was added to "$100" as if they were the same.
- **What changed:** the numbers are read together with what stands next to them
  ([`written_numbers.py`](../backend/scripts/data_analysis_agent/written_numbers.py)).
  - **Words count:** thousand, lakh, million, crore and billion, and also "$5M". In a
    column called "Sales (million)", "5 million" stays 5.
  - **Mixed currencies** are still added up, but the panel says so: "Sales" has different
    currencies, such as "$100" and "€200" in B3. Nothing was converted, so they count as
    100 and 200. Cells that only show a currency count too
    ([`sheet_numbers.py`](../backend/scripts/data_analysis_agent/runtime/services/sheet_numbers.py)).
  - **Percentages:** a cell that shows 20% holds 0.2, while the text "20%" counted as 20.
    In one column, both count as 20 now.
- **Fixed as well:**
  - "What is the price after the discount?" got no answer if the discount was in percent.
  - A column "Sales ($)" turned the units sold in the next column into dollars.
  - For [Edit mode](#p14-approved-plans-never-start), which can't change the sheet yet:
    a margin of 20% would have been written as 2000%.
- **Checked with real Gemini:** 15 questions about such sheets, all with the right numbers.
  "What is the total price after the discount?" was added up in 7 of 8 tries. The eighth
  answer listed the right price of every item instead.
- **Good to know:**
  - The letters k, m and b only count next to a currency, because 18K is also gold.
  - Only $, €, £ and ₹ are known. An amount such as "¥500" or "CHF 500" counts as an empty
    cell, and the panel names it.
  - In a column called "Discount" with nothing but percentage cells, 10% stays 0.1, as in
    a formula.
- **Tests:** [`test_data_analysis_written_numbers.py`](../backend/tests/test_data_analysis_written_numbers.py)
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P36. European numbers in a CSV file

**Fixed** on 24 December 2026, and checked by importing a file in the real page.

- **What happened:** `1.200` became 1.2, while `1.300,50` in the same column became
  1300.5. The total was wrong, and nothing said so.
- **What changed:** the whole column shows if the comma or the dot marks the decimals
  ([`csv_reader.py`](../backend/scripts/data_analysis_agent/spreadsheet_io/csv_reader.py)).
  If it doesn't, the other columns do. If nothing in the file shows it, a message right
  after the import says how the number was read: "1.200" in D2 can mean 1200 or 1.2. It
  was read as 1200.
- **In a sheet:** numbers that are stored as text are read the same way, and the message
  is in the panel.
- **Checked with real Gemini:** the total of `1.200`, `1.300,50` and `950` was 3450.5. In
  the real page, a file with `1.200`, `12.500` and `950` showed the message.
- **Good to know:** a file with only one column and decimal commas is still split in two,
  because the comma also separates columns.
- **Tests:** [`test_data_analysis_spreadsheet_io.py`](../backend/tests/test_data_analysis_spreadsheet_io.py)
  and [`test_data_analysis_written_numbers.py`](../backend/tests/test_data_analysis_written_numbers.py).

### P37. "Top 3" shows every row

**Fixed** on 24 December 2026, and checked in the real page.

- **What happened:** "Show the 3 highest sales" and "Which order had the highest sales?"
  put the right rows on top, but showed all the others below them.
- **What changed:** plans have a new step that keeps only the first rows
  (`TopRowsStep` in [`plans.py`](../backend/scripts/data_analysis_agent/runtime/models/plans.py)).
  It also works for each group, such as the best product in every region, and for "the
  first 5 rows".
- **Equal values:** "the highest" shows all rows that share first place. "Top 3" has
  exactly 3 rows, and the panel says: 1 more row has the same "Sales" as number 3 and was
  left out.
- **Checked with real Gemini:** 13 questions, such as the second highest sale, the best
  product of every region and the last 2 rows. All were right, and "highest first" still
  shows every region.
- **Good to know:** a row without a value is neither the highest nor the lowest.
- **Tests:** [`test_data_analysis_top_rows.py`](../backend/tests/test_data_analysis_top_rows.py)
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P38. Order numbers show as "[redacted]"

**Fixed** on 24 December 2026, and checked in the real page.

- **What happened:** order numbers such as `A-1001` in a column called "Order ID", phone
  numbers and email addresses showed as "[redacted]" in the result, although they came
  from the user's own sheet.
- **What changed:** a result shows them as they are ([`previews.py`](../backend/scripts/data_analysis_agent/runtime/execution/results/previews.py)).
  Only the user who asked can see it.
- **The AI still doesn't get them.** What it sees goes through the privacy check as
  before, and a test makes sure of that.
- **Checked with real Gemini:** "Show all orders from the North region" and "Which customer
  email has the highest sales?" were right, with the phone numbers and emails as typed.
- **Good to know:** answers from before this fix keep "[redacted]". Ask again to get a
  new one.
- **Tests:** [`test_data_analysis_phase9_durability.py`](../backend/tests/test_data_analysis_phase9_durability.py),
  [`test_data_analysis_phase9_application.py`](../backend/tests/test_data_analysis_phase9_application.py)
  and `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py).

### P43. A second question about the same sheet is refused

**Fixed** on 25 December 2026, and checked by clicking in the real page. It turned up while
fixing P21, but it's older than that.

- **What happened:** a question about a sheet got its answer. Every later question about
  the same cells was refused with "version_id is already reserved for different content or
  provenance", in a small message that disappeared after a few seconds. Only a changed cell
  helped. It happened after:
  - a reload of the page
  - a cell that was changed and changed back
  - anything that leaves the cells as they are: a bold cell, a wider column, a new name for
    the sheet, or a change on another sheet of the workbook.
- **Why:** with every question, the backend saves a copy of the sheet. The copy's id comes
  from the cells ([`workbook_context.py:298`](../backend/scripts/data_analysis_agent/runtime/services/workbook_context.py#L298)),
  so the same cells get the same id. The page also counts every change in the workbook, and
  loading the workbook counts too: a reload took the counter from 14 to 21. The backend
  compared this counter as well, so the same sheet looked like other content under its id.
- **What changed:** the counter is left out of both comparisons. One is made when a copy is
  saved again ([`artifacts.py:29`](../backend/scripts/data_analysis_agent/runtime/repositories/artifacts.py#L29)). The other is
  for a big sheet, which the page uploads on its own before the question
  ([`workbook_context.py:1024`](../backend/scripts/data_analysis_agent/runtime/services/workbook_context.py#L1024)). The same
  cells use their saved copy again.
  - **Copies from before the fix** work as they are. Nothing in the database has to change.
  - **Edit mode** still gets the current counter in its plan. With the write step switched
    on, the Approve click was refused after a cell was made bold, and accepted when nothing
    had changed.
  - **A real difference** is still refused, such as another worksheet under the same id.
- **Checked in the real page** with made-up sales, a throwaway database and a scripted AI:
  first on the old code, then on the fixed code with the copies that the old code had
  saved. Every table matched a separate calculation.

| Case | Old code | Fixed code |
|---|---|---|
| The page is reloaded | Refused | North 130, as before |
| A cell is changed from 100 to 900 | North 930 | North 930 |
| The cell is changed back | Refused | North 130 again |
| A cell is made bold | Refused | North 130 |
| A column is made wider | Refused | North 130 |
| A cell on another sheet is changed | Refused | North 130 |
| Edit mode | Refused | North 130, and the plan has the current counter |
| A sheet with 9,000 rows is reloaded | Refused | North 707,701, as before |
| A second sheet with the same cells | Refused | Refused |

- **Checked with real Gemini:** one question, "Which region has the highest total sales?",
  about the sheet with 9,000 rows, after a reload and with a copy from before the fix. The
  answer was "North has the highest total sales: 707,701.", which is right.
- **Good to know:**
  - After a reload, the same question is calculated again instead of reused, because a
    calculation remembers the counter of its question.
  - A second sheet with exactly the same cells, such as a copy of a sheet, is still
    refused. To the backend it is another worksheet under the same id. Changing a cell in
    it helps.
  - Once Edit mode can change the sheet: a reload raises the counter like any change, so a
    plan from before a reload has to be asked for again.
- **Tests:** [`test_data_analysis_same_sheet.py`](../backend/tests/test_data_analysis_same_sheet.py)
  and [`test_data_analysis_artifact_storage.py`](../backend/tests/test_data_analysis_artifact_storage.py).

### P44. Gemini's notes on the plan card can be wrong

**Tested** with real Gemini by the project owner, and the code was read on 25 December
2026. Not fixed yet.

- **What happens:** with its plan, Gemini writes notes about what it took for granted. The
  plan card shows them under "Assumptions", word for word, and nothing checks them.
  - **A note can be wrong.** For "Which region has the highest total sales?", a note said
    "Sales with missing regions are excluded from the regional grouping." The plan didn't
    do that: orders without a region were compared as a group of their own.
  - **A note can show internal names:** "The region column is c_0003 and the sales column
    is c_0005."
- **Where:** `plan.assumptions` in [`proposed-action-card.tsx:99`](../frontend/my-app/components/data-analysis/analyst/proposed-action-card.tsx#L99).
  The backend only counts the notes: with more than two, a plan has to wait for approval
  ([`validation.py:1105`](../backend/scripts/data_analysis_agent/runtime/planning/validation.py#L1105)).
- **Ideas for a fix**, not decided: write the notes with normal code from the plan's steps,
  as [P21](#p21-written-answers) does for the sentence. Or at least show column names
  instead of `c_0003`.

### P46. Messages show twice

**Tested** on 25 December 2026 in the real page, while checking
[P23](#p23-the-full-result). It was there before P23. Not fixed yet.

- **What happens:** with a sheet open, every short message of the page shows twice: once
  at the bottom in the middle, and once at the bottom right, inside the sheet. "The file
  couldn't be downloaded. Try again." is one of them.
- **Why:** the page and the sheet (Univer) both show messages with the library sonner,
  version 2.0.7. It keeps one list of messages, and both places show the whole list.
- **Where:** the page's own place is in [`data-analysis-shell.tsx:28`](../frontend/my-app/components/data-analysis/data-analysis-shell.tsx#L28).
  Univer adds its place when a sheet opens.
- **Idea for a fix**, not tried: give the page's place a name (`id`) and send the page's
  messages there (`toasterId`). sonner 2.0.7 has both.

### P47. An average can lose its decimals

**Tested** on 26 December 2026 with a scripted AI, while building
[P45](#p45-more-chart-types). Not seen with real Gemini. Not fixed yet.

- **What happens:** with its plan, the AI says what kind of number each new column holds.
  If it calls an average "whole numbers", the decimals are cut off. North sold 1,200, 900
  and 500. Its average is 866.67, and the table showed 866. Nothing says that something
  was cut.
- **Where:** [`grouping.py:76`](../backend/scripts/data_analysis_agent/runtime/execution/native/operations/grouping.py#L76)
  turns the result of every total, count and average into the type that the plan names.
- **Why it matters:** the column of the sheet holds whole numbers, so "whole numbers" is
  an easy mistake for an AI to make. In the 16 data questions, Gemini's averages were
  right.
- **Idea for a fix**, not tried: an average, a median and a standard deviation always keep
  their decimals, whatever the plan says.

**Step 2 is done**, except for P44, P46 and P47. All [20 questions](#the-20-test-questions) give a
correct answer or a clear message. P35 to P38 turned up while fixing P32, and they are fixed
as well.

---

## Step 3: sentences, charts and the full result

### P21. Written answers

**Fixed** on 25 December 2026, and checked in the real page.

- **What happened:** every answer was only a table.
- **What changed:** normal code writes one short sentence from the finished result, and
  the page shows it above the table ([`sentences.py`](../backend/scripts/data_analysis_agent/runtime/execution/results/sentences.py)).
  There is no AI call. So the numbers always match the table, it costs nothing, and phone
  numbers and emails never go to an AI.
  - **It uses the full result**, not just the 20 rows that the page gets.
  - **It looks like the table:** the same column names, numbers, dates, % and currencies.
  - **It's saved with the table**, so a reused result has its sentence too.
  - **It only says what the numbers show.** The plan's steps tell which column names a row
    and which number the question is about ([`table_facts.py`](../backend/scripts/data_analysis_agent/runtime/execution/results/table_facts.py)).
- **Checked with real Gemini:** 7 questions about 45 made-up orders. Every number matched a
  separate calculation:

| Question | Sentence |
|---|---|
| What is the total profit? | Total profit: 17,299. |
| Which region has the highest total sales? | North and South have the highest total sales: 9,887 each. |
| What are the top 3 products by sales? | The top 3 by total sales: Phone (14,015), Laptop (10,953) and Tablet (10,500). |
| Show the monthly sales trend | The month of Jun 1, 2025 has the highest total sales: 12,079. |
| What is the profit margin per region? | Rows with no region have the highest profit margin: 0.600029. |
| What is the profit margin per region in percent? | Rows with no region have the highest profit margin: 60.002854%. |
| Show all orders with sales above 500 | 28 of 45 rows match this question. |

- **Good to know:**
  - There is no sentence if a table is empty, because the page already says that no rows
    match. The same goes for a column with different currencies: "€200" and "$100" count
    as 200 and 100, so "the highest" could be wrong.
  - If more than three rows share the highest value, or a row has no clear name, the
    sentence leaves the names out: "Highest total sales: 140, in 4 rows."
  - Results from before this fix open without a sentence. Ask again to get one.
  - `compose_response` stays off. It would be an extra step after the table, and the last
    step becomes the result ([`dag.py:97`](../backend/scripts/data_analysis_agent/runtime/execution/dag.py#L97)), so the table
    would be lost. Longer answers written by an AI come later, in
    [P42](#p42-an-explain-this-button). That AI must never see private values, which a
    result shows since [P38](#p38-order-numbers-show-as-redacted).
- **Tests:** [`test_data_analysis_sentences.py`](../backend/tests/test_data_analysis_sentences.py),
  `WholeAnswerPathTests` in [`test_data_analysis_answer_path.py`](../backend/tests/test_data_analysis_answer_path.py)
  and [`verify-result-preview.mjs`](../frontend/my-app/scripts/verify-result-preview.mjs).

### P22. Charts

**Fixed** on 25 December 2026, and checked in the real page. The panel draws bars and
lines. Pies, areas, scatter charts and histograms came with
[P45](#p45-more-chart-types).

- **What happened:** an answer was only a sentence and a table. Gemini was told in three
  places that the agent can't make charts, and the page had no chart library.
- **What changed:** the panel shows a chart under the result table when it helps. The
  table and its sentence always stay.
  - **Gemini only chooses:** "bar", "line" or no chart, and the columns. It writes that in
    the plan it makes anyway, so there is no extra AI call:
    `"chart": {"type": "line", "x": "month", "y": ["total_sales"], "series": null}`
  - **Normal code does the rest** ([`charts.py`](../backend/scripts/data_analysis_agent/runtime/execution/results/charts.py)).
    It checks the choice against the finished result and takes every number from there.
  - **It uses the full result**, up to 500 points, not just the 20 rows that the page gets.
  - **A mistake in the chart never costs the answer.** If a column isn't there, the type
    is unknown or anything else is wrong, the chart is dropped. The table and the sentence
    are shown as always.
  - **Nothing new is saved.** The page asks for the chart when it shows an answer
    ([`analysis_executions.py:388`](../backend/apis/analysis_executions.py#L388)), and the
    backend works it out again from the plan of that question. So an answer from the
    history shows its chart again. And two questions that share one calculation each get
    their own chart: bars for one, a line for the other.
- **Where the first plan was wrong:** it wanted to switch on the chart step that the plan
  format already has (`VisualizationStep`, [`plans.py:763`](../backend/scripts/data_analysis_agent/runtime/models/plans.py#L763)).
  That loses the table:
  - Every step counts as a calculation, and the last one becomes the result
    ([`dag.py:97`](../backend/scripts/data_analysis_agent/runtime/execution/dag.py#L97)). With a chart step at the end there was no
    table, only "Plan ready" or "Something went wrong while answering this question."
  - Leaving the chart step out of the calculation wasn't enough. One slip in it still
    refused the whole answer: a missing title, a wrong column or the type "pie".

  So the chart is a small field of its own in the plan, next to the steps
  ([`plans.py:1005`](../backend/scripts/data_analysis_agent/runtime/models/plans.py#L1005)), and `VisualizationStep` stays hidden. If
  Gemini writes a chart step anyway, the backend moves it into that field
  ([`planner.py:688`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L688)).
- **A wrong chart is worse than none**, so the code is strict:
  - Bars start at 0. An empty value is a gap, never a 0.
  - A line needs dates, months or numbers along the bottom. Names come in alphabetical
    order, with Friday before Monday, so they get bars and the note "Shown as bars: a line
    needs dates or numbers along the bottom."
  - A month without orders isn't in the table at all. The line breaks there, and the
    read-out under the pointer shows "—" for that month.
  - There is no chart if a column mixes currencies ([P35](#p35-5-million-counts-as-5)), if
    two numbers have different units, such as sales and a margin in %, for a single point,
    for two rows with the same label, or if it would need more than five colors.
  - If not everything fits, a note says so: "The 20 highest of 45." or "The last 500 of
    600 points." Nothing is left out silently.
  - The question counts too. "No chart" means none, also if Gemini sends one. "As a line
    chart" or "as a bar chart" wins over Gemini's choice. A type that isn't there yet gets
    a line such as "Heatmaps aren't available yet." Until
    [P45](#p45-more-chart-types), a pie got that line as well.
  - A question that asks for a chart hears why there is none, such as "No chart, because a
    column has amounts in different currencies."
- **How it looks** ([`result-chart-card.tsx`](../frontend/my-app/components/data-analysis/analyst/result-chart-card.tsx)):
  - Names, numbers, dates and % are written like the table. A name such as `c_0001` is
    never shown.
  - The heading comes from the column names, such as "Total sales by month". Gemini writes
    no title, because nothing checks its texts
    ([P44](#p44-geminis-notes-on-the-plan-card-can-be-wrong)).
  - A month is "Jun 2025", also when it is stored as its first day.
  - Bars lie on their side, with the names in a column on the left and each number at the
    end of its bar. The panel is only 320 to 480 pixels wide, and names under upright bars
    would overlap. A long name wraps onto up to four lines.
  - The scale of a line shortens big numbers, such as 50K. The read-out under the pointer
    has the full number.
  - The five colors passed a check for contrast and color blindness on the page's dark
    background ([`globals.css:81`](../frontend/my-app/app/globals.css#L81)): `#338ced`, `#e76624`,
    `#00a888`, `#d28e05` and `#e24d8b`.
- **The six questions**, as the panel answers them:

| Question | Chart |
|---|---|
| "Show monthly sales as a line chart" | A line, as asked |
| "How did sales change each month?" | A line, the AI's choice |
| "Compare sales by region" | Bars, the AI's choice |
| "What are the total sales?" | None, it's one number |
| "Show all orders from North" | None, it's a list |
| "Compare sales by region, no chart" | None, as asked |

- **Checked in the real page** with made-up data, a throwaway database and a scripted AI,
  with the panel at its narrowest and at its widest. No two labels overlapped.

| Case | What the panel shows |
|---|---|
| Sales and costs by region | Two bars per region, and a list of the colors |
| Sales by region and product | One color per product, and "—" where a region has no such product |
| 45 products with long names | "The 20 highest of 45.", and every name in full, on up to four lines |
| The products that sell the least | "The 20 lowest of 45." |
| 89 days | A line through all 89 days, though the table shows 20 rows |
| 600 days | "The last 500 of 600 points." |
| A month without orders | The line breaks in March |
| An empty value | "—" instead of a bar |
| An empty label | A bar named "—", as in the table |
| A sale without a date | "1 row has no month, so it isn't in the chart." |
| Negative numbers | Bars to the left of the 0 line |
| Two currencies | No chart, and the panel says why |
| A pie | "Pie charts aren't available yet. Bar and line charts are." It is a pie since [P45](#p45-more-chart-types) |
| A line over regions | Bars, with the note |
| A mistake in the chart | The table and the sentence, without a chart |
| The same question as bars, then as a line | Bars, then a line, from one calculation |
| Five regions over six months | Five lines in five colors, with a gap in one of them |
| Edit mode | The same chart |
| An old answer from the history | Its chart again |
| An answer from before this fix | The table and the sentence, as before |

- **Checked with real Gemini:** only the first of the six questions, to save money. The
  other five ran with the scripted AI. Asked about 8 made-up orders, Gemini chose
  `{"type": "line", "x": "c_month", "y": ["c_total_sales"]}`. The panel showed "Jan 2025
  has the highest total sales: 2,000.", the table and a line with a gap in March. The plan
  didn't wait for approval, and every number matched a separate calculation.
- **Good to know:**
  - Answers from before this fix open without a chart. Ask again to get one.
  - The chart comes once the answer is finished. The note about different currencies is
    only complete then.
  - A gap is only made where the code is sure: the plan made the months itself, or the
    labels are periods such as "2025-06" or "2025 Q2". Other dates keep their real
    distance, and nothing is put between them.
  - Too many bars: bars over time keep the last 20, and other bars the 20 highest. If the
    table starts with the lowest one, they keep the 20 lowest. Two numbers per name leave
    room for 20 names, and five colors for 8.
  - Gemini's rules got version 2.8.0 with this fix, 2.9.0 with
    [P23](#p23-the-full-result) and 2.10.0 with [P45](#p45-more-chart-types)
    ([`plans.py:46`](../backend/scripts/data_analysis_agent/runtime/models/plans.py#L46)). The
    chart isn't part of a plan's fingerprint, so plans from before this fix stay valid.
  - `npx shadcn@latest add chart` also adds the package `cn` and a card component. The
    page needs neither, because it has its own `cn` in `lib/utils.ts`. Both were removed
    again.
- **Why Recharts** (compared on 25 December 2026): shadcn's chart component is built
  on it and comes in the style this page uses (`base-nova`), with tooltips and dark
  mode. It supports React 19, is free (MIT), and 500 points is easy for it. ECharts has
  more chart types but would need its own styling. Univer's charts inside the sheet
  seem to be part of its paid Pro version.
- **Tests:** [`test_data_analysis_charts.py`](../backend/tests/test_data_analysis_charts.py)
  has the rules and the route. It also asks 31 questions through the whole backend, and
  compares the numbers of their charts with a separate calculation. For each mistake in a
  chart, it checks that the table and the sentence stay.
  [`verify-result-chart.mjs`](../frontend/my-app/scripts/verify-result-chart.mjs) checks how the page
  lays a chart out: no labels that overlap, and numbers written like the table.

### P23. The full result

**Fixed** on 25 December 2026, and checked in the real page with a scripted AI. Follow-up
questions aren't checked with real Gemini yet.

- **What happened:** the page only got the first 20 rows of a result
  ([`previews.py:30`](../backend/scripts/data_analysis_agent/runtime/execution/results/previews.py#L30)),
  and there was no way to open or download the rest. Each question also started from
  zero, so a follow-up like "now only North" had nothing to build on.
- **What changed, part 1: every row.** Under the 20 rows, the panel has two buttons now.
  - **"Show all 450 rows"** opens the table in a larger view. It reads 200 rows at a time
    ([`analysis_executions.py:448`](../backend/apis/analysis_executions.py#L448)), and
    "Show more rows" gets the next ones. If the 20 rows are already all of them, the
    button says "Larger view".
  - **"Download"** saves every row as an Excel file or a CSV file
    ([`analysis_executions.py:489`](../backend/apis/analysis_executions.py#L489)). The
    file is named after the question, such as "Show all orders.xlsx".
  - **Both read the result that is stored anyway**
    ([`full_result.py`](../backend/scripts/data_analysis_agent/runtime/execution/results/full_result.py)).
    Nothing new is saved, so answers from before this fix open and download too.
  - **Only the user who asked** gets the rows, as with the 20 rows.
  - **The larger view stops at 40,000 cells**, so that the page stays quick. It then says
    "Showing 8,000 of 9,000 rows. The page stops here. Download the file to get all
    9,000." A file always has every row.
- **The files** are written for people. The stored file itself is never handed out: its
  first row has names such as `c_0001`, an empty cell is `\N`, and February of a sheet
  without years is `month-02`.
  - **Both files** have the column names of the table, with the unit in the name, such as
    "Margin (%)". The numbers under it are plain numbers. February is "February", as in
    the page.
  - **Excel:** one sheet, "Result", with a bold first row that stays in place. Text is
    stored as text, so "00123" keeps its zeros and "=1+1" is never calculated. Dates are
    real dates.
  - **CSV:** opens in Excel with "€" and "é" intact. A text that would run as a formula
    gets an apostrophe in front. A phone number such as "+49 170 1234567" stays as it is.
  - **Excel comes first in the menu**, because it can say what is text. A CSV file can't,
    so a spreadsheet that opens one turns "00123" into 123.
  - **Too big for Excel:** over 2,000,000 cells, the backend answers "This result is too
    big for an Excel file. Download it as CSV." A result has at most 250,000 cells today,
    so this only matters if that limit is raised.
- **What changed, part 2: follow-up questions.** Under an answer, the panel has a button
  "Ask a follow-up". The question box then shows "Follow-up to: Compare sales by region",
  and the next question builds on that one.
  - **The new question keeps its thread:** the answer that it follows, and up to five
    questions before it ([`follow_up.py`](../backend/scripts/data_analysis_agent/runtime/follow_up.py)).
  - **Every step reads them in one line:**
    `Earlier question: "Compare sales by region" Follow-up question: "now only North"`
  - **There is no extra AI call.** Gemini reads that line in the two calls it makes
    anyway, and writes a new plan.
  - **The answer is calculated from the sheet again**, not from the older answer. So it
    uses the sheet as it is now, and the older result doesn't have to be kept.
  - **A normal question is sent exactly as before.** Only a follow-up adds one paragraph
    to Gemini's rules ([`planner.py:154`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L154)
    and [`extractor.py:84`](../backend/scripts/data_analysis_agent/analysis/services/requirements/extractor.py#L84)).
  - **The chart follows the thread too.** The newest question that says something about a
    chart decides ([`charts.py:255`](../backend/scripts/data_analysis_agent/runtime/execution/results/charts.py#L255)).
    After "Show monthly sales as a line chart", the follow-up "now only North" keeps the
    line, and "make it a bar chart" changes it.
  - **Only your own answers can be followed.** For another user's answer, or one that is
    gone, the backend says "The answer that this question follows can't be found. Ask it
    as a new question." ([`run_service.py:191`](../backend/scripts/data_analysis_agent/runtime/services/run_service.py#L191)).
    The question stays in the box.
- **When a question is a follow-up:** only when the user chose it, and the box shows it
  ([`follow-up.ts`](../frontend/my-app/lib/data-analysis/follow-up.ts)).
  - "Ask a follow-up" under an answer switches it on. The answer to a follow-up keeps it
    on, so a thread goes on without another click.
  - The ✕ in the box switches it off.
  - It goes off by itself on another worksheet, and when another answer is opened. An
    answer from the history, or after a reload, starts without it.
  - If a follow-up gets no answer, such as "Needs more detail", the next question follows
    the answer before it.
  - The card and the history show the thread: "Follow-up to: Compare sales by region →
    now only North".
- **Why a button, and not a guess:** the page can't know if "now only North" belongs to
  the answer above it. A wrong guess gives a wrong answer that looks right, such as "only
  North" in a question about other data. With the button, the user sees what the question
  builds on, and can drop it.
- **Checked in the real page** with made-up data, a throwaway database and a scripted AI,
  with the panel at its narrowest and at its widest. Every row in the page and in the
  files matched a separate calculation.

| Case | What the page shows |
|---|---|
| A list of 450 orders | "Showing 20 of 450 rows". The larger view shows 200, then 400, then all 450 |
| The same list as a file | "Show all orders.xlsx" and "Show all orders.csv" with all 450 rows. Order numbers, phone numbers, dates and notes with quotes or a line break are unchanged |
| Exactly 20 rows | "20 rows" and the button "Larger view" |
| 21 rows | "Show all 21 rows" |
| 60 rows with 30 columns | 13 rows under the answer. The larger view scrolls both ways |
| Months in a sheet without years | "January" in the page and in both files |
| No rows | "No rows", and neither button |
| 9,000 rows | The view stops at 8,000 rows and says so. Both files have all 9,000 |
| The rows can't be loaded | "The rows couldn't be loaded. Try again." The button "Try again" goes on where it stopped |
| The file is too big for Excel | The backend's sentence about CSV |
| The result isn't stored anymore | "This result isn't stored anymore. Ask the question again." |
| An answer from before this fix | Opens and downloads like a new one |
| "Compare sales by region", then "now only North" | North 2,600, with "Total sales for North: 2,600." |
| Then "and by month" | North by month: 1,200, 900 and 500 |
| ✕, then "What are the total sales?" | A new question, sent without a thread |
| A follow-up to a line chart | Still a line, though the scripted AI chose bars |
| A follow-up that gets "Needs more detail" | The box names the first question again, and the next question follows that one |
| Another worksheet | The follow-up is off. Back on the first worksheet, it's on again |
| An answer from the history | No follow-up, until the button is clicked |
| The followed answer is gone | The backend's sentence, and the question stays in the box |
| Edit mode | The same buttons, and a follow-up is planned from the same line |
| A window 390 or 800 pixels wide | The larger view fits |

- **Made up by the check:** in three of these cases, the page got an error in place of
  the backend's reply: rows that can't be loaded, a file that is too big, and a result
  that isn't stored anymore. The backend's own replies for them are in its tests.
- **Not checked with real Gemini.** The scripted AI always gives the ideal plan. So these
  checks show that the thread reaches the AI and that the plan is carried out. They
  don't show that Gemini reads "now only North" the right way.
- **Good to know:**
  - In the page, a text longer than 120 characters is cut and ends with "…". A file has
    the whole text.
  - A file writes dates and months so that they sort by time: 2025-06-01 and "2025-06",
    where the page writes "Jun 1, 2025" and "Jun 2025". A column with a date and a time
    is text in a file.
  - Each click on "Show more rows" reads the stored file again. With 9,000 rows, a click
    took under half a second and the Excel file under one second. That was without the
    real file storage.
  - The larger view closes when the window gets wider or narrower than 1,024 pixels,
    because the panel is built again there.
  - Gemini's rules have version 2.9.0 now, and the rules for reading a question 1.5.0. So
    what a question needs is worked out once more, also for a question that was asked
    before.
  - A thread keeps the last five questions before the new one. A very long one is cut
    after 500 characters.
  - Messages show twice with a sheet open. That was there before
    ([P46](#p46-messages-show-twice)).
- **Tests:** [`test_data_analysis_full_result.py`](../backend/tests/test_data_analysis_full_result.py)
  has the rows, both files and the two routes. It also asks questions through the whole
  backend and compares the rows and both files with a separate calculation.
  [`test_data_analysis_follow_up.py`](../backend/tests/test_data_analysis_follow_up.py) has the thread,
  Gemini's rules, the chart of a thread, and follow-ups through the whole backend. It also
  checks that a normal question is sent as it was before this fix.
  [`verify-full-result.mjs`](../frontend/my-app/scripts/verify-full-result.mjs) and
  [`verify-analyst-panel.mjs`](../frontend/my-app/scripts/verify-analyst-panel.mjs) check the page's side.

**Step 3 is built.** Its first goal is reached: "Show monthly sales as a line chart" draws
the right chart with one correct sentence above it. Two checks with real Gemini are still
open, because they cost money and need the owner's go-ahead: a few follow-up questions,
and the 16 [data questions](#the-20-test-questions) for the whole step.

---

## Step 4: PDFs

### P24. PDF tables are never extracted

**Read**, and tried with real Gemini.

- **What happens:** after a PDF is uploaded in the browser, the agent only gets
  its text, never its tables.
- **Where:** the upload route [`chats.py:184`](../backend/apis/chats.py#L184)
  never calls `ingest_data_analysis_pdf` ([`pipeline.py:288`](../backend/scripts/data_analysis_agent/extraction/pipeline.py#L288)).
  Only the command-line script [`run_ingestion.py`](../backend/scripts/data_analysis_agent/extraction/run_ingestion.py#L50)
  does.
- **Tried with real Gemini:** six questions about a made-up PDF of three pages, asked in
  the agent. None got an answer, not even one with the number in plain text. They took
  38 to 107 seconds each. Three of them stopped because the AI's list of facts was longer
  than allowed ([`extractor.py:85`](../backend/scripts/data_analysis_agent/analysis/services/completion/extractor.py#L85)).
- **On a new setup** it is worse: every PDF question fails at once. The search index for
  tables only exists after that command-line script has run once.
- **Fix:** extract tables on upload and show which ones were found.
- **Watch out:** that function also replaces the chat's text chunks, so uploads
  need a version that only handles tables. PDFs uploaded earlier need it too.

### P25. Docling isn't installed

**Tested** on two PDFs without it:

| PDF | Pages | Tables found | Accepted | Pages that need Docling |
| --- | --- | --- | --- | --- |
| PDF Solutions, 2024 annual report | 104 | 2 | 0 | 35 |
| Amazon Conservation Team, 2023 | 41 | 5 | 5 | 0 |

**Fix:** install [`requirements-docling.txt`](../backend/requirements-docling.txt)
in its own Python environment and set `DATA_ANALYSIS_DOCLING_PYTHON` to that
Python.

### P26. A fifth PDF is refused

**Read.** The analysis page keeps one chat for the whole workspace, and a chat
allows 4 PDFs ([`settings.py:49`](../backend/config/settings.py#L49)).

**Fix:** don't count analysis PDFs towards the chat limit, or raise
`MAX_PDFS_PER_CHAT`.

### P27. One source per question

**Read.** A question sends either the open sheet or one PDF
([`analysis-run-provider.tsx:409`](../frontend/my-app/components/data-analysis/analysis-run-provider.tsx#L409)),
so the agent can't compare the two. Leave this until charts work for both.

### P39. European numbers in a PDF

**Tested** by reading single numbers.

- **What happens:** in a table from a PDF, `1.300,50` becomes 1.3005 and `12,50` becomes
  1250. "$200" loses its sign, so the panel can't warn about mixed currencies as in
  [P35](#p35-5-million-counts-as-5).
- **Where:** `_parse_scalar` in [`table_extractor.py:386`](../backend/scripts/data_analysis_agent/extraction/utils/table_extractor.py#L386)
  reads every cell on its own.
- **Fix:** use [`written_numbers.py`](../backend/scripts/data_analysis_agent/written_numbers.py)
  for the whole column, as the sheets do since [P36](#p36-european-numbers-in-a-csv-file).

**Step 4 is done when** a table from a PDF becomes a chart.

---

## Setup

### P28. The backend won't start without an index update

**Tested.** On a database that hasn't had the update, the whole backend stops at
startup, chat included, with "Phase-8 MongoDB indexes require migration"
([`mongodb.py:189`](../backend/db/mongodb.py#L189)). Run this from `backend/`:

```bash
.venv/bin/python -m scripts.migrate_phase8_indexes
```

**Fix:** add this to the setup steps in the README, which doesn't mention it.

### P29. Library versions aren't fixed

**Read.** [`requirements.txt`](../backend/requirements.txt) lists LangChain
without a version. P2 depends on how LangChain behaves, so a new install can act
differently. Pin the versions that work.

---

## PDF chat

### P30. PDFs without an outline can't be summarised

**Tested** with a 104-page annual report.

- **What happens:** "Summarise this PDF" replies "This PDF does not have an
  outline stored yet". Questions about the same PDF work.
- **Where:** [`level1_pdf_with_outline.py:868`](../backend/scripts/intention_pipelines/summarization_pipeline/level1_pdf_with_outline.py#L868)
- **Why:** summaries are built from the PDF's own outline (its bookmarks), and many
  PDFs have none. 3 of the 4 sample PDFs in this project don't.
- **Fix:** when there is no outline, summarise the pages in order instead.

---

## Later: more chart types

### P45. More chart types

**Built** on 26 December 2026, and checked in the real page: pies, areas, scatter charts
and histograms. Box plots, heatmaps and the charts that need Python are
[P48](#p48-box-plots-heatmaps-and-charts-that-need-python).

- **What happened:** the panel drew bars and lines ([P22](#p22-charts)). A question that
  asked for another type got its table, its sentence and "Pie charts aren't available yet.
  Bar and line charts are."
- **What changed:** the panel draws four more types. The rest works as in P22. Gemini only
  chooses the type and the columns. Normal code checks that choice and takes every number
  from the full result ([`charts.py`](../backend/scripts/data_analysis_agent/runtime/execution/results/charts.py)).
  Nothing new is saved, and a mistake in the chart never costs the answer. The page keeps
  that promise now as well: if drawing a chart fails there, the panel shows the table and
  its sentence without a chart
  ([`result-chart-card.tsx:131`](../frontend/my-app/components/data-analysis/analyst/result-chart-card.tsx#L131)).
- **A type that doesn't fit the numbers is drawn as one that does**, and a note says why.
  A pie of averages becomes bars, for example. The user asked for a chart, so they get the
  one that is right.
- **Pie:**
  - Only for the parts of one whole. The code reads the plan for that
    ([`charts.py:617`](../backend/scripts/data_analysis_agent/runtime/execution/results/charts.py#L617)): the numbers must
    be the totals or the counts of every group, with no rows left out afterwards.
    Percentages that add up to 100 are fine as well.
  - Averages become bars: "Shown as bars: a pie needs totals or counts, which add up to a
    whole." So do a top 3, a number below 0, and two numbers for each name.
  - At most five slices, the largest first. With more names, the four highest stay and a
    gray slice adds up the others: `The 4 highest of 45. The other 41 are added up as
    "Other".`
  - The shares are rounded so that they add up to exactly 100.
- **Area:**
  - Like a line: it needs dates, months or numbers along the bottom. One color is a line
    with a light fill down to 0, and a gap where the table has no value.
  - Several colors lie on top of each other, so that the top edge is their total. That
    only makes sense for the parts of one total, such as the sales of each region, with
    none below 0. A region without rows in one month counts as 0 then.
  - Averages, or sales and costs, add up to nothing useful. They become lines: "Shown as
    lines: areas lie on top of each other. That needs parts of one total, with none
    missing or below 0."
- **Scatter chart:**
  - A dot for each row: one number column along the bottom and one up the side. The
    scales start where the numbers do, not at 0.
  - Up to three colors. In a scatter chart any two colors can lie side by side, and only
    the first three of the five passed the check for that. With more values, the dots
    have one color and a note says so.
  - More than 500 rows: about 500 are picked evenly from left to right, with the lowest
    and the highest among them. "499 of 900 rows, picked evenly. The lowest and the
    highest are among them."
  - A row without one of the two numbers is left out, and a note says how many.
- **Histogram:**
  - Gemini returns the rows, and the code counts them into groups with round edges, such
    as 200 to under 400. Few rows get 5 groups, and many get up to about 20.
  - Whole numbers in a small range get one bar each, such as ratings from 1 to 5.
  - A table that is already grouped has nothing to count: "Shown as bars: a histogram
    counts one column of numbers."
- **The question counts**, as in P22. "As a pie chart" wins over Gemini's choice. A type
  that still isn't there gets "Heatmaps aren't available yet. Bar, line, area, pie and
  scatter charts are, and histograms too."
- **How it looks** ([`result-chart-card.tsx`](../frontend/my-app/components/data-analysis/analyst/result-chart-card.tsx)):
  - A pie is a ring with the total in the middle. A list has every name with its number
    and its share, so nothing has to be read off a slice. The list is beside the pie in a
    wide panel and under it in a narrow one. Pointing at a slice or at a name shows which
    two belong together.
  - The scales of a scatter chart and of a histogram say what they are, with the unit:
    "Price (USD)".
  - The pointer only has to be near a dot, within 24 pixels. The arrow keys go from dot to
    dot.
  - The bars of a histogram touch, and the numbers under them stand at the edges of the
    groups. The read-out says "400 to 599" for whole numbers, and "5% to under 10%" for
    others.
  - The read-out of areas that lie on top of each other also has their total.
- **Where the plan was changed:**
  - The plan said that a pie only fits the parts of one total, and named one check: no
    negative numbers. That check isn't enough, because averages are above 0 too. So the
    code reads from the plan how the numbers were made.
  - The slice for the rest is a gray of its own
    ([`globals.css:91`](../frontend/my-app/app/globals.css#L91)), and not a fifth color, so that it
    doesn't look like one more name. It passed the color check beside the blue and the
    yellow, the only slices that it can touch.
  - Slices are harder to compare than bars. So the list of a pie has every number, and
    Gemini is told to choose a pie only when the question asks for one.
  - Bars and lines are sent to the page exactly as before. The new fields are only sent
    with a chart that has them.
  - A chart is worked out in a thread of its own
    ([`execution_reader.py:231`](../backend/scripts/data_analysis_agent/runtime/services/execution_reader.py#L231)), so
    the backend keeps answering meanwhile. A scatter chart of 100,000 rows takes about
    50 milliseconds.
- **Checked in the real page** with made-up data, a throwaway database and a scripted AI,
  with the panel at its narrowest and at its widest. No two labels overlapped, and nothing
  left the panel.

| Case | What the panel shows |
|---|---|
| The sales of four regions as a pie | A ring with 6,500 in the middle, and a list: North, 2,600, 40.0% |
| 45 products with long names as a pie | The four highest and a gray "Other" with 89.6%, and the note. Long names wrap in the list |
| Revenue in USD as a pie | The amounts as in the table. The total is too wide for the middle, so it is the last row of the list |
| Average sales by region as a pie | Bars: "Shown as bars: a pie needs totals or counts, which add up to a whole." |
| The top 3 regions as a pie | Bars: "Shown as bars: the table leaves rows out, so its numbers are no whole." |
| A profit below 0 as a pie | Bars: "Shown as bars: a pie can't show a number below 0." |
| Monthly sales as an area | One area, with a gap in March |
| Monthly sales of five regions as an area | Five areas on top of each other, and the note that the top edge is their total. The read-out has each region and the total |
| Average sales per month by region as an area | Lines, with the note |
| Sales by region as an area | Bars: "Shown as bars: an area needs dates or numbers along the bottom." |
| Units against price for 60 orders | 60 dots, and the scales "Units" and "Price" |
| The same, colored by product | Three colors, and a list of them |
| Weight against price for 900 rows | "499 of 900 rows, picked evenly. The lowest and the highest are among them." |
| A margin in % against a price in USD | The scales "Margin (%)" and "Price (USD)", with 20% and 100 on them |
| A scatter plot of sales by region | Bars: "Shown as bars: a scatter chart needs two columns of numbers." |
| A histogram of 60 prices | Five groups from 200 to 1,200. The read-out says "400 to 599" and 16 rows |
| A histogram of units from 1 to 12 | One bar for each number |
| A histogram of 900 weights | 11 groups, and a label under every second edge in a narrow panel |
| A histogram of a margin in % | Edges such as 5% and 10%. The last group reads "50% to 55%" |
| A histogram of sales by region | Bars: "Shown as bars: a histogram counts one column of numbers." |
| A heatmap | "Heatmaps aren't available yet. Bar, line, area, pie and scatter charts are, and histograms too." |
| The pointer on a dot, or near one | The read-out of that dot: its order, its price and its units |
| The arrow keys in a scatter chart | From dot to dot, from left to right. Home, End and Escape work too |
| The pointer on a slice, or on a name in the list | Both stand out, and the other slices step back |
| "make it a bar chart" after a pie | Bars from the same numbers. "and as a donut" keeps the pie |
| A pie that fails while it is drawn, made up for this check | The table and the sentence, without a chart. The next answer has its chart |

- **Checked with real Gemini:** three questions about made-up sheets, one for each type
  that Gemini has to plan in a new way. Each took two calls and was right the first time,
  and no plan waited for approval. Every number matched a separate calculation. An area
  wasn't asked for: Gemini plans it like a line, which P22 checked.

| Question | What Gemini chose | In the panel |
|---|---|---|
| "Show total sales by region as a pie chart" | `{"type": "pie", "x": "c_0002", "y": ["total_sales"]}`, with the totals of each region | A pie of four regions, with 6,500 in the middle |
| "Draw a histogram of the prices" | `{"type": "histogram", "x": "c_0003", "y": []}`, with the 60 rows | Five groups from 200 to 1,200 |
| "Draw a scatter chart of units against price" | `{"type": "scatter", "x": "c_0003", "y": ["c_0004"]}`, with the 60 rows | 60 dots, with the price along the bottom |

- **Good to know:**
  - Gemini is told to choose one of the four new types only when the question asks for
    that chart. Otherwise it still chooses between bars, a line and no chart.
  - An answer from before this change that asked for a pie shows its pie when it is opened
    again. The chart is worked out each time, and such an answer has the totals that a pie
    needs.
  - A scale names its unit when the column has one. A column has one when its heading or
    its cells say so, such as "Price (USD)" or "$100". A number format alone, such as
    `$#,##0.00`, gives the table and the chart no unit.
  - Recharts draws all four types, so no second chart library was needed.
  - Gemini's rules got version 2.10.0 ([`plans.py:46`](../backend/scripts/data_analysis_agent/runtime/models/plans.py#L46)).
- **Found while checking:** with the pointer exactly on a dot, the read-out vanished. The
  dot took the pointer away from the layer that looks for the nearest dot. The pointer
  goes through the dots now.
- **Tests:** [`test_data_analysis_more_charts.py`](../backend/tests/test_data_analysis_more_charts.py)
  has the rules of each type. It also asks 13 questions through the whole backend, and
  compares the numbers of their charts with a separate calculation.
  [`verify-result-chart.mjs`](../frontend/my-app/scripts/verify-result-chart.mjs) checks how the page lays
  each type out, in a narrow and in a wide panel.

### P48. Box plots, heatmaps and charts that need Python

**Not built yet.** A question that asks for one of them gets its table, its sentence and a
line such as "Heatmaps aren't available yet. Bar, line, area, pie and scatter charts are,
and histograms too." Bubble, radar, treemap, funnel and waterfall charts get that line as
well.

**Order:**

1. Box plot and heatmap. Recharts has neither ready-made, so ECharts could be added
   just for those.
2. Clusters, confusion matrix and correlation matrix. The design needs Python for
   these, and the agent can't run Python yet.

**For each new type**, as for [P45](#p45-more-chart-types):

- **Backend:** move it from `_NOT_YET` to `_DRAWN` in
  [`charts.py:274`](../backend/scripts/data_analysis_agent/runtime/execution/results/charts.py#L274), and write its rules. A wrong
  chart is worse than none.
- **Gemini:** name the type in its rules ([`planner.py:89`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L89))
  and raise `PLANNER_PROMPT_VERSION`.
- **Page:** draw it in [`result-chart-card.tsx`](../frontend/my-app/components/data-analysis/analyst/result-chart-card.tsx),
  and add its cases to [`verify-result-chart.mjs`](../frontend/my-app/scripts/verify-result-chart.mjs).
- **Check** it in the real page, with the panel narrow and wide.

---

## Later: the AI model

Finish the app first. Steps 3 and 4 change what the agent tells the AI, so a model
chosen now would have to be tested again anyway. The model is only a setting, so it can
change at any time.

**If an answer is wrong before then,** check whose mistake it is:

- **The code's**, such as a number that is read or added up wrong: fix it right away. A
  different model wouldn't help.
- **The AI's**, such as a plan that answers a different question: add it to this list.

| Question | What the AI did | Model | How often |
| --- | --- | --- | --- |
| What is the total price after the discount? | Listed the right price of each item, without the total | Gemini 3.5 Flash-Lite | 1 of 8 |

### P40. Which AI model to use

**Tested** on 25 December 2026 with 4 questions for each new model. The Gemini column
comes from earlier tests.

| | Gemini 3.5 Flash-Lite (now) | GPT-6 Luna | Claude Haiku 5.5 |
| --- | --- | --- | --- |
| Best selling item in each region | Right | Right | Wrong: the biggest single sale |
| Total price after the discount | Right 7 of 8 times | Right, on the second try | Right |
| Profit margin per region in percent | Right | Right | Right |
| Monthly sales trend | Right | Right | Right, after pressing Approve |
| AI time per question | about 4 s | about 19 s | about 15 s |
| Cost of 1,000 questions | $6.40 | $2.90 | $3.50 |

- **For now:** stay with Gemini. It's the fastest, and it got all 16 standard questions right.
- **Try later:** GPT-6 Luna with less thinking, which should make it faster. Switch only if
  it gets all 16 standard questions right. Prices and models change, so compare again first.
- **Where:** `DATA_ANALYSIS_PLANNER_MODEL` ([`planner.py:270`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L270))
  and `DATA_ANALYSIS_REQUIREMENTS_MODEL` ([`extractor.py:110`](../backend/scripts/data_analysis_agent/analysis/services/requirements/extractor.py#L110))
  change only the data agent. PDF chat keeps `MAIN_LLM_MODEL`.

### P41. Every question pays for the same text

**Read**, and measured without an AI call.

- **What happens:** the big AI call sends about 12,000 tokens, and about 80% of them are the
  same every time. Gemini charges 90% less for text it has just seen, but the agent never
  gets that price.
- **Why:** Gemini only recognises text at the start of a call, and at least 4,096 tokens of
  it. The question comes before most of the fixed text.
- **Where:** `propose` in [`planner.py:325`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L325), and `repair` below it.
- **Fix:** put `output_contract` before `planning_context`, then check with a few questions
  that the answers stay right and the cost drops.
- **Saves:** up to 40%, when questions come within a few minutes of each other.

### P42. An "Explain this" button

**Idea**, not a bug. It builds on [P21](#p21-written-answers).

P21 gives every answer one plain sentence. Some questions, such as "Summarise this
sheet", deserve a few more. A button under the answer asks for them, so the extra AI call
is only paid for when someone wants it (about $0.001 and 2 seconds).

1. Normal code works out the facts from the full result, such as the highest value, the
   lowest value and the change over time.
2. The AI only puts those facts into a few sentences. Phone numbers, emails and other
   private values are hidden from it first.
3. Normal code checks that every number in the text matches the facts. If one doesn't, the
   page keeps showing only the plain sentence.

---

## Why the tests passed anyway

The backend tests replaced exactly the parts that broke:

| Problem | What the tests used instead |
| --- | --- |
| P1 | No real AI calls, so a retired model went unnoticed. The free check in P1 now covers this. |
| P2 | A stand-in planner. `get_planning_llm` was never called. |
| P3 | An in-memory store. The one MongoDB lookup test read an empty result. |
| P4 | A plan that only filters rows, so nothing was sorted. |
| P5 | Real numbers, not the text that the cleaning step writes. |
| P6 | Nothing compared the steps offered to the AI with the steps that can run. |
| P43 | A page that always sent the same counter, 1. A test question can set it now. |

The tests for P2 to P6 use the real parts instead.

---

## The 20 test questions

Use these to check Step 2. The sheet had 36 rows and the columns Month, Region,
Product, Units, Price, Sales, Cost and Profit.

"Old word rules" shows what P7 did to a question, even when the AI understood it
perfectly. "Real Gemini" is the fixed code with `gemini-3.5-flash-lite`. "Right" means the
numbers matched a separate calculation. Questions 17 to 20 were buttons in the page, until
[P18](#p18-the-suggestion-buttons-dont-work) replaced them. Questions 5 and 6 were asked
before there were charts ([P22](#p22-charts)), so they came back as a table.

| # | Question | Old word rules | Real Gemini |
| --- | --- | --- | --- |
| 1 | What is the total sales by region? | Stops: "total sales" | Right |
| 2 | Show sales by region | Passes | Right |
| 3 | Show me sales by region please | Stops: "region please" | Right |
| 4 | sales by region and product | Stops: "region and product" | Right |
| 5 | Show sales by region as a bar chart | Stops: "region as a bar" | Right, as a table |
| 6 | Plot sales per region | Passes | Right, as a table |
| 7 | What is the average price per product? | Passes | Right |
| 8 | Which region has the highest sales? | Passes | Right |
| 9 | Top 3 products by sales | Stops: "Sales" | Right |
| 10 | Show the monthly sales trend | Passes | Right |
| 11 | What is the total profit? | Stops: "total profit" | Right |
| 12 | What is the total cost per region? | Stops: "total cost" | Right |
| 13 | Compare sales and cost for each region | Passes | Right |
| 14 | Total units sold per product | Passes | Right |
| 15 | What is the profit margin per region? | Stops: "margin" | Right |
| 16 | What are the sales in the North region? | Passes | Right |
| 17 | Summarise this sheet | Stops | Totals and averages of the number columns |
| 18 | Find missing values | Stops | Right: "No missing values were found." |
| 19 | Create a formula | Stops | Added a profit margin column |
| 20 | Compare selected columns | Stops | Totals by region and product |

---

## How this was checked

- **First round:** the real page and backend ran against a throwaway MongoDB, with
  uploaded files kept in memory. A script replaced the AI models and always gave
  the ideal reply, so those failures come from the project's own code.
- **Second round:** real Gemini models, asked through the backend directly instead
  of the page. That took about 340 small AI calls and cost roughly $0.80. Only
  made-up sales data was sent.
- **After fixing P1:** PDF chat, a quiz and summaries, asked through the backend
  with real Gemini. See [P1](#p1-the-main-gemini-model-is-gone).
- **After fixing P2 to P6:** 20 questions through the backend and one in the real
  page, with real Gemini. See [the results](#tests-and-results-for-p2-to-p6).
  Together with a short trial of the P8 fix, that took 86 small AI calls and cost
  about $0.19.
- **After fixing P7 to P10 and P12:** the 16 data questions through the backend with real
  Gemini. The first run gave 14 of 16. After fixing the bar chart and profit margin
  questions, it gave 16 of 16. With questions the sheet can't answer and awkward sheets,
  that took 130 small AI calls and cost about $0.36.
- **After fixing P11, P13 to P20, P33 and P34:** the 16 data questions, the new
  suggestions, awkward sheets, approved plans, Edit mode and a PDF through the backend
  with real Gemini, and the most important ones by clicking in the real page. That showed
  four more mistakes in Gemini's plans, which are fixed as well:
  - "What are the sales in the North region?" sometimes listed the rows, not the total.
  - "Without duplicate rows" kept one row per region.
  - A tax of 20% was written as 0, so the answer left it out.
  - A rent of 100 per region was taken off every row of that region. Such a plan now goes
    back to Gemini once. If it keeps the plan, as for a fee per order, the panel says that
    the amount was counted for every row.

  The last five runs of the 16 questions all gave 16 of 16. Everything together took
  780 small AI calls and cost about $2.21.
- **After fixing P31:** the 16 data questions again, about 140 questions about dates on
  made-up sheets, and three by clicking in the real page: typed dates, pasted dates and
  months across the top. That took 351 small AI calls and cost about $1.31.
- **After fixing P32:** the 16 data questions again, 39 questions about sheets with odd
  cells, and two by clicking in the real page. With repeats, that took 247 small AI calls
  and cost about $0.74.
- **After fixing P35 to P38:** the 16 data questions twice, 31 questions about units,
  European numbers, top lists and private values, and an imported file, a top list and
  Edit mode by clicking in the real page. With repeats, that took 245 small AI calls and
  cost about $0.81.
- **After fixing P21:** 7 questions with real Gemini, 2 of them in the real page. That took
  14 small AI calls and cost about $0.05. The rest was free: the sentences for 695 tables
  from plans that Gemini had made for earlier fixes, and the other cases in the real page
  with a scripted AI.
- **Trying other models for [P40](#p40-which-ai-model-to-use):** 4 questions each for GPT-6
  Luna and Claude Haiku 5.5, through the backend. That took 17 small AI calls and cost
  about $0.03.
- **After fixing P43:** every case by clicking in the real page with a scripted AI, on the
  old code and on the fixed code, and one question with real Gemini. That took 2 small AI
  calls and cost about $0.01.
- **After building P22:** every case by clicking in the real page with a scripted AI, with
  the panel narrow and wide, and one of the six questions with real Gemini. That took 2
  small AI calls and cost about $0.01.
- **After building P23:** every case by clicking in the real page with a scripted AI, with
  the panel narrow and wide, and in small windows. There was no real Gemini call, so it
  cost nothing. Follow-up questions still have to be asked with real Gemini.
- **After building P45:** every case by clicking in the real page with a scripted AI, with
  the panel narrow and wide, and three questions with real Gemini: a pie, a histogram and
  a scatter chart. That took 6 small AI calls and cost about $0.02.
- **Not checked:** the real database and file storage, and signed-in use.
