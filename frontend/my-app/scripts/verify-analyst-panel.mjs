/**
 * Check what the AI Analyst panel tells the user, and what it sends for an approval.
 *
 * These are P13 and P17 to P19 in docs/known-problems.md. The page said "Waiting for
 * approval" when the agent needed a clearer question, "Completed" when a run had failed,
 * and offered questions that the agent can't answer. The Approve button sent the
 * version of the sheet for plans that don't change it, and the backend refused that.
 *
 * P23 is here too: which answer the next question follows, for a follow-up question
 * such as "now only North".
 *
 * Run with:  npm run verify:analyst-panel
 */

import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

/* ---------------- compile the real modules for Node ---------------- */
// `npm run typecheck` checks the types, so this only has to produce JavaScript.

const workspace = mkdtempSync(join(tmpdir(), "analyst-panel-"));
const modules = ["run-status.ts", "plan-approval.ts", "suggestions.ts", "follow-up.ts"];
for (const name of modules) {
  // They only import types from other modules, so those lines can go.
  const source = readFileSync(`lib/data-analysis/${name}`, "utf8")
    .replace(/^import type [\s\S]*?;\n/gm, "");
  if (/^import /m.test(source)) throw new Error(`${name} now needs another module`);
  writeFileSync(join(workspace, name), `// @ts-nocheck\n${source}`);
}
execFileSync(
  "./node_modules/.bin/tsc",
  [
    "--target", "es2022",
    "--module", "es2022",
    "--moduleResolution", "bundler",
    "--lib", "es2022,dom",
    "--outDir", join(workspace, "out"),
    ...modules.map((name) => join(workspace, name)),
  ],
  { stdio: "inherit" },
);
writeFileSync(join(workspace, "out", "package.json"), '{ "type": "module" }');
const load = (name) => import(pathToFileURL(join(workspace, "out", name)).href);
const { answerNotes, canTryAgain, isWorking, needsAnotherQuestion, runStatusLabel, stopReasons } =
  await load("run-status.js");
const { writeTargets } = await load("plan-approval.js");
const { sheetSuggestions } = await load("suggestions.js");
const { canStartFollowUp, earlierQuestions, followUpLine, followedAnswer, hasAnswer } =
  await load("follow-up.js");

let failed = 0;

function check(name, actual, expected) {
  const passed = JSON.stringify(actual) === JSON.stringify(expected);
  console.log(`${passed ? "ok  " : "FAIL"} ${name}`);
  if (passed) return;
  failed += 1;
  console.log(`       expected ${JSON.stringify(expected)}`);
  console.log(`       got      ${JSON.stringify(actual)}`);
}

const issue = (code, message, retryable = false) => ({ code, message, retryable, count: 1 });
const run = (fields) => ({ outcome: null, warnings_summary: [], errors_summary: [], ...fields });

/* ---------------- P17: the agent says what it needs ---------------- */

const unclear = run({
  status: "waiting",
  phase: "plan_validation",
  outcome: "clarification_required",
  warnings_summary: [
    issue("requirements_extraction_fallback", "Something about the pipeline."),
    issue("planner_cannot_answer", "The sheet has no column with salaries."),
  ],
});
check("an unclear question isn't waiting for approval", runStatusLabel(unclear), "Needs more detail");
check("the user hears what is missing", stopReasons(unclear), ["The sheet has no column with salaries."]);
check("and can ask again", needsAnotherQuestion(unclear), true);
check(
  "a question that stops before the plan needs more detail too",
  runStatusLabel(run({ status: "waiting", phase: "evidence_preparation" })),
  "Needs more detail",
);

const missing = run({
  status: "succeeded",
  phase: "completed",
  outcome: "unanswerable",
  warnings_summary: [issue("needs_more_detail", "I couldn't match this to your data: Target.")],
});
check("a question without an answer isn't completed", runStatusLabel(missing), "No answer found");
check("the user hears why", stopReasons(missing), ["I couldn't match this to your data: Target."]);
check("and can ask something else", needsAnotherQuestion(missing), true);

const approval = run({ status: "waiting", phase: "approval", outcome: "plan_ready" });
check("a plan that waits for approval says so", runStatusLabel(approval), "Waiting for approval");
check("and needs no other question", needsAnotherQuestion(approval), false);
check(
  "an approved plan is in the queue",
  runStatusLabel(run({ status: "waiting", phase: "execution", outcome: "queued_for_execution" })),
  "Queued",
);

/* ---------------- P19: a failed run says that it failed ---------------- */

const failure = run({
  status: "failed",
  phase: "completed",
  outcome: "failed",
  warnings_summary: [issue("needs_more_detail", "An older note.")],
  errors_summary: [
    issue("ai_service_busy", "The AI service is busy right now.", true),
    issue("ai_service_busy", "The AI service is busy right now.", true),
  ],
});
check("a failed run isn't completed", runStatusLabel(failure), "Failed");
check("its saved error is shown once", stopReasons(failure), ["The AI service is busy right now."]);
check("a busy service is worth another try", canTryAgain(failure), true);
check(
  "a wrong API key isn't",
  canTryAgain(run({ status: "failed", errors_summary: [issue("ai_service_refused", "No.")] })),
  false,
);
check("a failed run is no longer busy", isWorking(failure), false);
check(
  "a finished run is completed",
  runStatusLabel(run({ status: "succeeded", phase: "completed", outcome: "completed" })),
  "Completed",
);
check(
  "only notes about the answer are shown with it",
  answerNotes(run({
    warnings_summary: [
      issue("identical_rows", "2 rows are identical."),
      issue("profile_cache_missed", "Something about the pipeline."),
      issue("fixed_amount_per_row", "The rent was counted for every row."),
      issue("unclear_dates", "01/05/2025 can mean two days."),
      issue("odd_cells", '"pending" in C5 isn\'t a number.'),
      issue("needs_more_detail", "A reason to stop."),
    ],
  })),
  [
    "2 rows are identical.",
    "The rent was counted for every row.",
    "01/05/2025 can mean two days.",
    '"pending" in C5 isn\'t a number.',
  ],
);
check(
  "a failed run has no answer to explain",
  answerNotes(run({
    status: "failed",
    warnings_summary: [issue("total_rows_left_out", "The total row was left out.")],
  })),
  [],
);

/* ---------------- P13: an approval names the cells that will change ---------------- */

const target = {
  workbook_id: "workbook-1",
  worksheet_id: "sheet-1",
  source_range_a1: "A1:C9",
  base_workbook_revision: 4,
  base_snapshot_hash: "hash",
  placement_policy: "adjacent_right",
};
check(
  "a plan that only reads needs no proof that the sheet is the same",
  writeTargets({ write_intents: [{ kind: "create_artifact", intent_id: "result" }] }),
  [],
);
check(
  "two results next to the same table are one place",
  writeTargets({
    write_intents: [
      { kind: "write_workbook", intent_id: "one", target },
      { kind: "write_workbook", intent_id: "two", target },
    ],
  }),
  [target],
);

/* ---------------- P18: suggestions that fit the open sheet ---------------- */

/** Dates arrive as numbers, so the page marks which cells they are in. */
function sheet(rows, dateColumns = []) {
  return {
    values: rows,
    cell_types: rows.map((row, index) =>
      row.map((cell, column) => {
        if (cell === null) return "blank";
        if (index > 0 && dateColumns.includes(column)) return "date";
        return typeof cell === "number" ? "number" : "string";
      }),
    ),
  };
}

check(
  "the names come from the sheet",
  sheetSuggestions(sheet([
    ["Region", "Sales", "Cost"],
    ["North", 100, 60],
    ["North", 130, 70],
    ["South", 140, 90],
  ])),
  [
    "Show Sales by Region",
    "Which Region has the highest Sales?",
    "Compare Sales and Cost by Region",
    "Find missing values",
  ],
);
check(
  "an ID, a date and a price aren't added up, and every order is its own group",
  sheetSuggestions(sheet(
    [
      ["Date", "Order ID", "Order", "Product", "Price", "Units"],
      [45660, 1, "A-1", "Laptop", 900, 3],
      [45661, 2, "A-2", "Phone", 500, 5],
      [45662, 3, "A-3", "Phone", 500, 2],
    ],
    [0],
  )),
  [
    "Show Units by Product",
    "Which Product has the highest Units?",
    "What is the average Units by Product?",
    "Find missing values",
  ],
);
check(
  "an empty row above the table doesn't matter, nor does a second table",
  sheetSuggestions(sheet([
    [null, null, null, null, null],
    [null, "Region", "Sales", null, "Bonus"],
    [null, "North", 100, null, 5],
    [null, "South", 140, null, 5],
  ])),
  [
    "Show Sales by Region",
    "Which Region has the highest Sales?",
    "What is the average Sales by Region?",
    "Find missing values",
  ],
);
check(
  "one other word in a column doesn't matter",
  sheetSuggestions(sheet([
    ["Region", "Sales"],
    ["North", 100],
    ["North", "pending"],
    [7, 140],
  ])),
  [
    "Show Sales by Region",
    "Which Region has the highest Sales?",
    "What is the average Sales by Region?",
    "Find missing values",
  ],
);
check(
  "but a column with only numbers is safer, and a room or TRUE isn't an amount",
  sheetSuggestions(sheet([
    ["Region", "Room", "Paid", "Gate", "Room revenue"],
    ["North", 101, true, 1, 100],
    ["North", 102, false, 2, 130],
    ["South", 103, true, "B3", 140],
  ])),
  [
    "Show Room revenue by Region",
    "Which Region has the highest Room revenue?",
    "What is the average Room revenue by Region?",
    "Find missing values",
  ],
);
check(
  "only numbers",
  sheetSuggestions(sheet([["Sales"], [100], [140]])),
  ["What is the total Sales?", "What is the average Sales?", "Find missing values"],
);
check(
  "only text",
  sheetSuggestions(sheet([["Region"], ["North"], ["North"]])),
  ["How many rows are there for each Region?", "Find missing values"],
);
check("no names above the columns", sheetSuggestions(sheet([[1, 2], [3, 4]])), []);
check("an empty sheet", sheetSuggestions(sheet([[null]])), []);

/* ---------------- P23: a follow-up question names the answer that it builds on ---------------- */

const BOOK = "the-open-workbook";
const OPEN = { artifactId: BOOK, worksheetName: "Sales" };
const answered = (fields = {}) => ({
  run_id: "run-1",
  prompt: "Compare sales by region",
  status: "succeeded",
  outcome: "completed",
  active_artifact_id: BOOK,
  follows_run_id: null,
  earlier_prompts: [],
  ...fields,
});
const first = answered();
const second = answered({
  run_id: "run-2",
  prompt: "now only North",
  follows_run_id: "run-1",
  earlier_prompts: ["Compare sales by region"],
});
const third = answered({
  run_id: "run-3",
  prompt: "and by month",
  follows_run_id: "run-2",
  earlier_prompts: ["Compare sales by region", "now only North"],
});
const firstAnswer = { runId: "run-1", question: "Compare sales by region" };
const secondAnswer = { runId: "run-2", question: "now only North" };
/** The user made the link with this run on the screen, and the Sales sheet open. */
const linkedAt = (runId, worksheetName = "Sales") => ({ runId, worksheetName });

check("a question is a new one until the user says otherwise", followedAnswer(first, OPEN, null), null);
check("so its answer offers a follow-up", canStartFollowUp(first, OPEN, null), true);
check("the button makes the next question a follow-up", followedAnswer(first, OPEN, linkedAt("run-1")), firstAnswer);
check("and is gone while the link is on", canStartFollowUp(first, OPEN, linkedAt("run-1")), false);
check(
  "a link that was made under another answer doesn't count here",
  followedAnswer(first, OPEN, linkedAt("run-9")),
  null,
);

check(
  "the answer to a follow-up goes on with the thread, once the panel says so",
  followedAnswer(second, OPEN, linkedAt("run-2")),
  secondAnswer,
);
check(
  "an answer of a thread from the history starts without the link",
  followedAnswer(third, OPEN, null),
  null,
);
check("but it offers one", canStartFollowUp(third, OPEN, null), true);
check(
  "the link of the answer before it doesn't reach it",
  followedAnswer(second, OPEN, linkedAt("run-1")),
  null,
);
check("without a link, the button is there", canStartFollowUp(second, OPEN, null), true);

for (const [why, fields] of [
  ["needs a clearer question", { status: "waiting", phase: "plan_validation", outcome: "clarification_required" }],
  ["has no answer", { outcome: "unanswerable" }],
  ["failed", { status: "failed", outcome: "failed" }],
  ["was cancelled", { status: "cancelled", outcome: "cancelled" }],
  ["is still being answered", { status: "active", outcome: null }],
  ["waits for approval", { status: "waiting", phase: "approval", outcome: "plan_ready" }],
]) {
  check(
    `a follow-up that ${why} is replaced by the next question`,
    followedAnswer({ ...second, ...fields }, OPEN, linkedAt("run-2")),
    firstAnswer,
  );
  check(
    `in a longer thread too, if it ${why}`,
    followedAnswer({ ...third, ...fields }, OPEN, linkedAt("run-3")),
    secondAnswer,
  );
  check(`but not without the link, if it ${why}`, followedAnswer({ ...second, ...fields }, OPEN, null), null);
  check(
    `a first question that ${why} has nothing to follow`,
    followedAnswer({ ...first, ...fields }, OPEN, linkedAt("run-1")),
    null,
  );
  check(`and no button, if it ${why}`, canStartFollowUp({ ...first, ...fields }, OPEN, null), false);
  check(`a run that ${why} has no answer`, hasAnswer({ ...first, ...fields }), false);
}

const onOrders = { artifactId: BOOK, worksheetName: "Orders" };
check("on another worksheet, the link is off", followedAnswer(second, onOrders, linkedAt("run-2")), null);
check("but the user can make it there", canStartFollowUp(second, onOrders, linkedAt("run-2")), true);
check(
  "and then it counts for that worksheet",
  followedAnswer(second, onOrders, linkedAt("run-2", "Orders")),
  secondAnswer,
);
check("back on the first worksheet, that one is off", followedAnswer(second, OPEN, linkedAt("run-2", "Orders")), null);
check(
  "a worksheet with a new name is another worksheet",
  followedAnswer(first, { artifactId: BOOK, worksheetName: "Sales 2025" }, linkedAt("run-1")),
  null,
);

const anotherBook = { artifactId: "another-workbook", worksheetName: "Sales" };
check("another workbook is open, so there is no link", followedAnswer(first, anotherBook, linkedAt("run-1")), null);
check("and no button", canStartFollowUp(first, anotherBook, null), false);
const nothingOpen = { artifactId: null, worksheetName: null };
check("nothing is open", followedAnswer(second, nothingOpen, linkedAt("run-2", null)), null);
check(
  "a run without a workbook is never followed",
  followedAnswer({ ...second, active_artifact_id: null }, nothingOpen, linkedAt("run-2", null)),
  null,
);
check("no run on the screen", followedAnswer(null, OPEN, linkedAt("run-1")), null);
check("so no button", canStartFollowUp(null, OPEN, null), false);

const fromAnOlderBackend = { ...first };
delete fromAnOlderBackend.follows_run_id;
delete fromAnOlderBackend.earlier_prompts;
check("a run from an older backend is a new question", followedAnswer(fromAnOlderBackend, OPEN, null), null);
check("it has no earlier questions", earlierQuestions(fromAnOlderBackend), []);
check("and no line above it", followUpLine(fromAnOlderBackend), null);
check("its answer can still be followed", followedAnswer(fromAnOlderBackend, OPEN, linkedAt("run-1")), firstAnswer);
check(
  "without an answer, it has nothing to fall back on",
  followedAnswer({ ...fromAnOlderBackend, status: "failed", outcome: "failed" }, OPEN, linkedAt("run-1")),
  null,
);

check("a new question has no line above it", followUpLine(first), null);
check("a follow-up says what it builds on", followUpLine(second), "Follow-up to: Compare sales by region");
check(
  "a longer thread, oldest first",
  followUpLine(third),
  "Follow-up to: Compare sales by region → now only North",
);

if (failed > 0) {
  console.error(`\n${failed} check(s) failed`);
  process.exit(1);
}
console.log(
  "\nThe panel says what happened, offers questions that fit the sheet, and knows which answer a follow-up builds on.",
);
