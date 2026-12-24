import type { WorkbookRangeSnapshot } from "@/lib/data-analysis/workbook-snapshot";

type SheetTop = Pick<WorkbookRangeSnapshot, "values" | "cell_types">;

/** Numbers that say nothing when they are added up, such as an ID or a price. */
const NOT_AN_AMOUNT =
  /%|\b(id|no|nr|number|code|zip|phone|year|month|day|age|price|rate|percent(age)?|margin)\b|\b(order|invoice|account|room|floor)$/i;

const isFilled = (cell: unknown) =>
  typeof cell === "string" ? cell.trim() !== "" : cell !== null && cell !== undefined;

/**
 * Questions that fit the open sheet, from its first rows.
 *
 * Each one names real columns, because the agent has to guess what is meant by
 * something like "Summarise this sheet", and guesses differently every time. Without
 * names above the columns there is nothing to suggest.
 */
export function sheetSuggestions({ values, cell_types }: SheetTop): string[] {
  const top = values.findIndex((row) => row.some(isFilled));
  if (top < 0) return [];
  const names = values[top];
  const rows = values.slice(top + 1);
  const left = names.findIndex(isFilled);

  const columns = [];
  // A gap in the names is where another table begins, so the columns stop there.
  for (let index = left; typeof names[index] === "string" && isFilled(names[index]); index += 1) {
    const name = String(names[index]).trim();
    const cells = rows.map((row) => row[index]).filter(isFilled);
    const numbers = cells.filter((cell) => typeof cell === "number").length;
    const words = cells.filter((cell) => typeof cell === "string").length;
    // Most cells decide, so one "pending" among the sales doesn't matter.
    columns.push({
      name,
      isAmount:
        numbers > cells.length / 2 &&
        !cell_types.some((row) => row[index] === "date") &&
        !NOT_AN_AMOUNT.test(name),
      hasOnlyNumbers: numbers === cells.length,
      isText: words > cells.length / 2,
      repeats: new Set(cells).size < cells.length,
    });
  }

  const amounts = columns.filter((column) => column.isAmount);
  // Numbers with a word among them can also be names, such as gate 1, 2 and "B3".
  const onlyNumbers = amounts.filter((column) => column.hasOnlyNumbers);
  const [amount, otherAmount] = onlyNumbers.length > 0 ? onlyNumbers : amounts;
  const texts = columns.filter((column) => column.isText);
  // "Sales by Region" says more than "Sales by Order", where every row is its own group.
  const group = texts.find((column) => column.repeats) ?? texts[0];

  const suggestions: string[] = [];
  if (amount && group) {
    suggestions.push(
      `Show ${amount.name} by ${group.name}`,
      `Which ${group.name} has the highest ${amount.name}?`,
      otherAmount
        ? `Compare ${amount.name} and ${otherAmount.name} by ${group.name}`
        : `What is the average ${amount.name} by ${group.name}?`,
    );
  } else if (amount) {
    suggestions.push(
      `What is the total ${amount.name}?`,
      `What is the average ${amount.name}?`,
    );
  } else if (group) {
    suggestions.push(`How many rows are there for each ${group.name}?`);
  }
  if (columns.length > 0 && rows.length > 0) suggestions.push("Find missing values");
  return suggestions;
}
