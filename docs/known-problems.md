# Data Analysis Agent: known problems

Checked on 23 December 2026 at commit `5ac7153`, first with a scripted AI and
then with real Gemini models. [remaining.md](../remaining.md) is mostly about
Edit mode and covers none of these problems.

**In short:** P1 to P6 are fixed. PDF chat, topic quizzes and summaries work
again, and the agent now gives its first answers. With real Gemini, 10 of 21
questions came back right. P8 stopped 6 of the others and P7 stopped 3.

**Watch out:** questions by month can show wrong dates and totals without any
warning ([P31](#p31-dates-are-read-wrong)).

There is a good reason to go on. With P1 to P8 and P12 worked around in a test
copy, real Gemini got all 16 data questions right, in about 8 seconds each.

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

- [ ] [P7. Normal wording is rejected](#p7-normal-wording-is-rejected)
- [ ] [P8. A suggested write blocks the whole answer](#p8-a-suggested-write-blocks-the-whole-answer)
- [ ] [P31. Dates are read wrong](#p31-dates-are-read-wrong)
- [ ] [P32. One odd cell stops the whole sheet](#p32-one-odd-cell-stops-the-whole-sheet)
- [ ] [P9. Identical rows are deleted](#p9-identical-rows-are-deleted)
- [ ] [P10. One selected cell replaces the whole table](#p10-one-selected-cell-replaces-the-whole-table)
- [ ] [P11. A busy AI service looks like a bad question](#p11-a-busy-ai-service-looks-like-a-bad-question)
- [ ] [P12. Slow questions start over](#p12-slow-questions-start-over)
- [ ] [P13. The Approve button is refused](#p13-the-approve-button-is-refused)
- [ ] [P14. Approved plans never start](#p14-approved-plans-never-start)
- [ ] [P15. Repeated calculations show no table](#p15-repeated-calculations-show-no-table)
- [ ] [P16. Trying again after a failure crashes](#p16-trying-again-after-a-failure-crashes)
- [ ] [P17. The agent never says what it needs](#p17-the-agent-never-says-what-it-needs)
- [ ] [P18. The suggestion buttons don't work](#p18-the-suggestion-buttons-dont-work)
- [ ] [P19. Failed runs say "Completed"](#p19-failed-runs-say-completed)
- [ ] [P20. The page opens without signing in](#p20-the-page-opens-without-signing-in)

**Step 3: not built yet**

- [ ] [P21. Written answers](#p21-written-answers)
- [ ] [P22. Charts](#p22-charts)
- [ ] [P23. The full result](#p23-the-full-result)

**Step 4: PDFs**

- [ ] [P24. PDF tables are never extracted](#p24-pdf-tables-are-never-extracted)
- [ ] [P25. Docling isn't installed](#p25-docling-isnt-installed)
- [ ] [P26. A fifth PDF is refused](#p26-a-fifth-pdf-is-refused)
- [ ] [P27. One source per question](#p27-one-source-per-question)

**Setup**

- [ ] [P28. The backend won't start without an index update](#p28-the-backend-wont-start-without-an-index-update)
- [ ] [P29. Library versions aren't fixed](#p29-library-versions-arent-fixed)

**PDF chat**

- [ ] [P30. PDFs without an outline can't be summarised](#p30-pdfs-without-an-outline-cant-be-summarised)

After that: Excel and PDF in one question, then Edit mode and the rest of
[remaining.md](../remaining.md).

---

## Step 1: stops every answer

### P1. The main Gemini model is gone

**Fixed** on 23 December 2026. This affected the whole app, not just the agent.

- **What happened:** OpenRouter retired `google/gemini-2.5-flash`. PDF chat
  answers, topic quizzes, PDF summaries and the agent's planning all failed.
- **What changed:** all four now use one setting, `main_llm_model` in
  [`settings.py:59`](../backend/config/settings.py#L59). It is
  `google/gemini-3.5-flash-lite`. To change it, set `MAIN_LLM_MODEL` in
  `backend/.env`. `SUMMARY_MODEL` and `DATA_ANALYSIS_PLANNER_MODEL` can still name
  a separate model.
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
- **What changed:** `JsonPlanner` in [`planner.py:182`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L182)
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
- **What changed:** [`staging.py:108`](../backend/scripts/data_analysis_agent/runtime/execution/native/staging.py#L108)
  turns that text back into a number. If it can't, the run stops and names the
  column instead of leaving a blank.
- **Fixed as well:** Yes/No columns came back blank, and so did text with a unit in
  it, such as "10%, BOGO, free". An empty column with a header stopped every
  question about the sheet.

### P6. Plans with a written answer finish with nothing

**Fixed** on 23 December 2026.

- **What happened:** the run ended as "succeeded" with no table and no text.
- **Why:** the plan used `compose_response`, a step that nothing can run yet.
- **What changed:** Gemini is only offered steps that can run. The step is gone
  from [`capabilities.py:15`](../backend/scripts/data_analysis_agent/runtime/models/capabilities.py#L15)
  and hidden in [`planner.py:120`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L120).
  [P21](#p21-written-answers) brings it back.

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
It just doesn't work every time until P8 is fixed.

---

## Step 2: wrong or missing answers

### P7. Normal wording is rejected

**Tested** with the [20 questions](#the-20-test-questions) at the end.

- **What happens:** "What is the total sales by region?" stops if the column is
  called "Sales".
- **Where:** [`requirements/validation.py:84`](../backend/scripts/data_analysis_agent/analysis/services/requirements/validation.py#L84)
  and [line 158](../backend/scripts/data_analysis_agent/analysis/services/requirements/validation.py#L158),
  and [`matcher.py:343`](../backend/scripts/data_analysis_agent/analysis/services/assessment/matcher.py#L343)
- **Why:** fixed word rules turn "total sales" or "region please" into columns
  that must exist, whatever the AI says. Matching is too strict as well. "Sales"
  against a "Sales" column scores 0.803 and needs 0.82, because the internal key
  `c_0002` is added to the name.
- **Fix:** when a sheet is open, let the planner see its real columns. That takes
  two changes, both tested:
  1. In `_readiness` ([`runner.py:534`](../backend/scripts/data_analysis_agent/analysis/services/assessment/runner.py#L534)),
     don't stop on these rules.
  2. In [`selection.py:425`](../backend/scripts/data_analysis_agent/analysis/services/preparation/selection.py#L425),
     always include the open sheet. Today it is dropped when no word matches a
     column.

  Also compare names without the internal key.

### P8. A suggested write blocks the whole answer

**Tested** with real Gemini.

- **What happens:** Ask is the page's default mode. If the AI adds "write this to
  the sheet" to a good plan, the whole answer is refused with "Ask mode cannot
  create artifacts or modify workbooks". `gemini-3.5-flash-lite` did this on 8 of
  16 questions, `gemini-3.8-flash` on none.
- **Where:** [`validation.py:680`](../backend/scripts/data_analysis_agent/runtime/planning/validation.py#L680)
- **Fix:** in Ask mode, drop the suggested write and keep the calculation, for
  example in `_draft` ([`service.py:516`](../backend/scripts/data_analysis_agent/runtime/planning/service.py#L516)).
  Nothing gets written either way. In the test copy, 7 of those 8 questions then
  came out right, and the last one did once P7 was fully fixed.
- **Watch out:** don't explain it in the plan's `assumptions`. With more than 2 of
  those, a plan waits for approval ([`contracts.py:99`](../backend/scripts/data_analysis_agent/runtime/planning/contracts.py#L99)),
  and approved plans never start (P14). This happened when the fix was tried.

### P31. Dates are read wrong

**Tested** with real Gemini. This one gives wrong answers without any warning. The
blank numbers of P5 used to hide it.

- **What happens:** on a sheet with dates in 2025, "Show the monthly sales trend"
  gave months in 2095. Some sales also landed in the wrong month, so February was
  466.00 instead of 511.50. Dates stored as text, such as `2025-01-05`, become just
  `2025`. A Month column such as `2025-01` works.
- **Where:** [`workbook-snapshot.ts:99`](../frontend/my-app/lib/data-analysis/workbook-snapshot.ts#L99),
  [`workbook_context.py:485`](../backend/scripts/data_analysis_agent/runtime/services/workbook_context.py#L485)
  and, for text, [`inference.py:212`](../backend/scripts/data_analysis_agent/analysis/services/profiling/inference.py#L212)
- **Why:** a spreadsheet stores a date as the number of days since 1900. The page
  sends that number, and when the plan turns it into a date, the engine counts from
  1970. For text, the rule that looks for a year runs before the one that looks for
  a full date.
- **Fix:** turn date cells into real dates when the sheet arrives. The page already
  marks which cells are dates. For text, look for a full date first.

### P32. One odd cell stops the whole sheet

**Tested** with a scripted AI.

- **What happens:** in a sheet of 40 rows, one `pending` or `#DIV/0!` in a number
  column stopped a question that didn't even use that column. The message,
  "Deterministic normalization validation failed", doesn't say where to look. A
  column of 20-digit IDs also stops the question, but there the message names the
  column.
- **Also:** some values change without a warning. "Maybe" in a Yes/No column counts
  as No if the sheet needs cleaning, and codes such as `02104` lose the zero.
- **Where:** [`runner.py:501`](../backend/scripts/data_analysis_agent/analysis/services/preparation/runner.py#L501),
  [`transform.py:368`](../backend/scripts/data_analysis_agent/analysis/services/preparation/transform.py#L368)
  and [`inference.py:250`](../backend/scripts/data_analysis_agent/analysis/services/profiling/inference.py#L250)
- **Fix:** only stop when the question needs that column, and say which cell is the
  problem. Keep long IDs and codes with a leading zero as text, and leave "Maybe"
  blank.

### P9. Identical rows are deleted

**Tested.** This one gives wrong answers without any warning.

- **What happens:** two North sales of 100 and one South sale of 50 give
  North = 100. The right answer is 200.
- **Where:** [`recipe.py:276`](../backend/scripts/data_analysis_agent/analysis/services/preparation/recipe.py#L276)
- **Why:** the cleaning step removes repeated rows from every source. In a
  spreadsheet without an order number, repeated rows are often real.
- **Fix:** keep all rows from spreadsheets, and tell the user if some are
  identical.

### P10. One selected cell replaces the whole table

**Tested.**

- **What happens:** after clicking a cell, the agent receives only that cell.
  With C7 selected, it got one empty cell instead of the table.
- **Where:** [`workbook-snapshot.ts:179`](../frontend/my-app/lib/data-analysis/workbook-snapshot.ts#L179)
- **Fix:** treat a single cell as "nothing selected" and send the whole table.
  Show the range that will be used.

### P11. A busy AI service looks like a bad question

**Tested** with real Gemini.

- **What happens:** when several questions run at once, OpenRouter sometimes
  refuses a call as "temporarily rate-limited". The agent then guesses what the
  question meant and stops with a confusing message. This hit 6 of 84 calls to
  `gemini-2.5-flash-lite` and none of 157 calls to `gemini-3.5-flash-lite`. PDF
  chat's small helper steps hit it too, but the chat still answers.
- **Where:** [`requirements/runner.py:91`](../backend/scripts/data_analysis_agent/analysis/services/requirements/runner.py#L91),
  and `max_retries=1` in [`extractor.py:97`](../backend/scripts/data_analysis_agent/analysis/services/requirements/extractor.py#L97)
  and [`resolver.py:85`](../backend/scripts/data_analysis_agent/analysis/services/assessment/resolver.py#L85)
- **Fix:** try a few more times with a pause, then say that the AI service is
  busy. It also helps to use `google/gemini-3.5-flash-lite` for these steps, by
  setting `DATA_ANALYSIS_REQUIREMENTS_MODEL` and `DATA_ANALYSIS_AMBIGUITY_MODEL`
  in `backend/.env`.

### P12. Slow questions start over

**Tested**, once by chance with real Gemini and then on purpose with a scripted
AI.

- **What happens:** the worker renews its claim on a question every 20 seconds.
  If the calculation is running at that moment, the question starts again from the
  beginning. That costs time and AI calls, and a long calculation never finishes.
- **Where:** `transition` in [`state_machine.py:854`](../backend/scripts/data_analysis_agent/runtime/services/state_machine.py#L854)
  and `_execute_plan` in [`worker.py:1211`](../backend/scripts/data_analysis_agent/runtime/services/worker.py#L1211)
- **Why:** the worker gives up its claim when the plan is queued and doesn't take
  it back when the calculation starts, so the next renewal fails.
- **Fix:** save the worker and its claim on the run again when the run goes from
  "waiting" to "active". Tested with a renewal every second: before, a question
  restarted 19 times without finishing. After, it finished on the first try.

### P13. The Approve button is refused

**Tested.**

- **What happens:** Approve replies "workbook changed after plan generation",
  even when nothing changed.
- **Where:** [`analysis-run-provider.tsx:428`](../frontend/my-app/components/data-analysis/analysis-run-provider.tsx#L428)
  and [`service.py:744`](../backend/scripts/data_analysis_agent/runtime/planning/service.py#L744)
- **Why:** the page always sends the sheet's version. The backend only expects it
  for plans that write to the sheet.
- **Fix:** only send it for plans that write to the sheet.

### P14. Approved plans never start

**Tested** on the backend, because P13 blocks the button.

- **What happens:** after approval, the run just waits until it expires (2 hours
  after it was created).
- **Where:** [`plans.py:412`](../backend/scripts/data_analysis_agent/runtime/repositories/plans.py#L412)
  sets the run to "waiting", but [`runs.py:743`](../backend/scripts/data_analysis_agent/runtime/repositories/runs.py#L743)
  only picks up "created" and "active" runs.
- **Fix:** let the worker pick up approved runs and start the calculation.

### P15. Repeated calculations show no table

**Tested.**

- **What happens:** a second question that needs the same calculation says
  "Complete · Reused", but no result appears.
- **Where:** `get_for_run` in [`executions.py:205`](../backend/scripts/data_analysis_agent/runtime/repositories/executions.py#L205)
- **Why:** the saved result belongs to the first run, and the page asks for it
  with the second run's ID.
- **Fix:** link the new run to the reused result.

### P16. Trying again after a failure crashes

**Tested.**

- **What happens:** once a calculation has failed, asking the same thing about
  the same data always ends in a general error.
- **Where:** `start` in [`executions.py:230`](../backend/scripts/data_analysis_agent/runtime/repositories/executions.py#L230)
- **Why:** the status goes back to "running" but the old `finished_at` stays, and
  the record isn't allowed to have both.
- **Fix:** clear `finished_at`, `failure_code` and `failure_message` when a
  calculation starts.

### P17. The agent never says what it needs

**Tested.**

- **What happens:** when the agent needs more detail, the status bar says
  "Waiting for approval", although there is nothing to approve. The page doesn't
  show what is missing, and there is no way to reply.
- **Where:** [`agent-activity-bar.tsx:47`](../frontend/my-app/components/data-analysis/activity/agent-activity-bar.tsx#L47)
  and [`ai-analyst-panel.tsx`](../frontend/my-app/components/data-analysis/analyst/ai-analyst-panel.tsx)
- **Fix:** show what the agent couldn't find and let the user ask again.

### P18. The suggestion buttons don't work

**Tested** for the four spreadsheet buttons. The PDF ones weren't tried.

- **What happens:** "Summarise this sheet", "Find missing values", "Create a
  formula" and "Compare selected columns" all stop without an answer.
- **Where:** [`ai-analyst-panel.tsx:50`](../frontend/my-app/components/data-analysis/analyst/ai-analyst-panel.tsx#L50)
- **Why:** none of them names a column, so P7 stops them.
- **Fix:** P7 first. All four then finish, but what they show changes from run to
  run, because the AI has to guess. Suggestions built from the open sheet, such as
  "Show Sales by Region", would be clearer. "Find missing values" should also say
  that nothing is missing, instead of "No rows".

### P19. Failed runs say "Completed"

**Tested**, except the history part, which was only read.

- **What happens:** a failed run shows a card titled "Completed" above the real
  error. Opening an older failed run from the history shows no error at all.
- **Where:** [`proposed-action-card.tsx:26`](../frontend/my-app/components/data-analysis/analyst/proposed-action-card.tsx#L26)
  and [`analysis-run-provider.tsx:203`](../frontend/my-app/components/data-analysis/analysis-run-provider.tsx#L203)
- **Fix:** take the title from the run's status, and load the saved error for
  finished runs.

### P20. The page opens without signing in

**Tested.**

- **What happens:** `/data-analysis` opens normally, then every question fails
  with a small "Unauthorized" message.
- **Where:** [`proxy.ts:10`](../frontend/my-app/proxy.ts#L10)
- **Fix:** add `/data-analysis(.*)` to the protected pages.

**Step 2 is done when** all [20 questions](#the-20-test-questions) give a correct
answer or a clear message.

---

## Step 3: not built yet

### P21. Written answers

**Read.** Nothing in the code writes a sentence such as "South has the highest
sales: 140". Build it from the finished result, so its numbers always match the
table. Then turn `compose_response` back on:

1. Let the engine run it ([`contracts.py:32`](../backend/scripts/data_analysis_agent/runtime/execution/contracts.py#L32)).
2. Offer it again ([`capabilities.py:15`](../backend/scripts/data_analysis_agent/runtime/models/capabilities.py#L15)).
3. In [`planner.py`](../backend/scripts/data_analysis_agent/runtime/planning/planner.py#L120), take
   `ComposeResponseStep` off the hidden steps and "written answers" off the list of
   things the agent can't do.

### P22. Charts

**Read.** The plan format for charts exists ([`plans.py:737`](../backend/scripts/data_analysis_agent/runtime/models/plans.py#L737))
but is switched off ([`capabilities.py:42`](../backend/scripts/data_analysis_agent/runtime/models/capabilities.py#L42)),
and the frontend has no chart library.

Draw each chart from the finished result table, so no new calculation is needed.
That takes:

1. a chart library in the frontend (Recharts fits the existing shadcn setup)
2. a backend route that returns up to 500 points, the limit already set in
   [`settings.py:258`](../backend/config/settings.py#L258)
3. a chart card under the result table, with bar and line first

### P23. The full result

**Read.** The page only gets the first 20 rows ([`previews.py:30`](../backend/scripts/data_analysis_agent/runtime/execution/results/previews.py#L30)),
and there is no way to open or download the rest. Each question also starts from
zero, so a follow-up like "now only North" has nothing to build on.

**Step 3 is done when** "Show monthly sales as a line chart" draws the right
chart with one correct sentence above it.

---

## Step 4: PDFs

### P24. PDF tables are never extracted

**Read.**

- **What happens:** after a PDF is uploaded in the browser, the agent only gets
  its text, never its tables.
- **Where:** the upload route [`chats.py:184`](../backend/apis/chats.py#L184)
  never calls `ingest_data_analysis_pdf` ([`pipeline.py:288`](../backend/scripts/data_analysis_agent/extraction/pipeline.py#L288)).
  Only the command-line script [`run_ingestion.py`](../backend/scripts/data_analysis_agent/extraction/run_ingestion.py#L50)
  does.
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
([`analysis-run-provider.tsx:356`](../frontend/my-app/components/data-analysis/analysis-run-provider.tsx#L356)),
so the agent can't compare the two. Leave this until charts work for both.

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

The tests for P2 to P6 use the real parts instead.

---

## The 20 test questions

Use these to check Step 2. The sheet had 36 rows and the columns Month, Region,
Product, Units, Price, Sales, Cost and Profit.

"Word rules today" shows what P7 does to a question, even when the AI understands
it perfectly. "Real Gemini" is one run of all 20 questions with
`gemini-3.5-flash-lite` and P1 to P8 and P12 worked around. "Right" means the
numbers matched a separate calculation.

| # | Question | Word rules today | Real Gemini |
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
| 17 | Summarise this sheet | Stops | Totals by region and product |
| 18 | Find missing values | Stops | "No rows", as nothing was missing |
| 19 | Create a formula | Stops | Added a calculated sales column |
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
- **Not checked:** the real database and file storage, signed-in use, and a full
  PDF question in the agent.
