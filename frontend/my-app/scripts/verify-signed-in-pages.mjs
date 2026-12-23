/**
 * Check which pages ask a visitor to sign in first.
 *
 * This is P20 in docs/known-problems.md. The data analysis page opened for everyone, and
 * then every question failed with "Unauthorized".
 *
 * Run with:  npm run verify:signed-in-pages
 */

import { readFileSync } from "node:fs";
import { createPathMatcher } from "@clerk/shared/pathMatcher";
import ts from "typescript";

/* ---------------- run the real proxy.ts, without Clerk's server ---------------- */

const clerk = {
  clerkMiddleware: (handler) => handler,
  // The same as Clerk's own function, for addresses.
  createRouteMatcher: (routes) => {
    const matches = createPathMatcher(routes);
    return (request) => matches(request.nextUrl.pathname);
  },
};
const { outputText } = ts.transpileModule(readFileSync("proxy.ts", "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
});
const proxy = {};
new Function("require", "exports", outputText)((name) => {
  if (name !== "@clerk/nextjs/server") throw new Error(`proxy.ts now needs ${name}`);
  return clerk;
}, proxy);

let failed = 0;

async function check(pathname, expected) {
  let asksToSignIn = false;
  const auth = { protect: async () => { asksToSignIn = true; } };
  await proxy.default(auth, { nextUrl: { pathname } });
  const passed = asksToSignIn === expected;
  if (!passed) failed += 1;
  console.log(
    `${passed ? "ok  " : "FAIL"} ${pathname} ${expected ? "asks to sign in" : "is open to everyone"}`,
  );
}

await check("/data-analysis", true);
await check("/data-analysis/anything", true);
await check("/chat", true);
await check("/chat/123", true);
await check("/quiz/exam", true);
await check("/", false);
await check("/sign-in", false);

if (failed > 0) {
  console.error(`\n${failed} check(s) failed`);
  process.exit(1);
}
console.log("\nEvery page that needs an account asks for it first.");
