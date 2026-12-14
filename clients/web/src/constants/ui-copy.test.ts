import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * UI copy must not talk about the implementation: endpoints, the API, env
 * flags, routes or HTTP verbs. This walks every string a user could read
 * (JSX text, and string or template literals written as prose) in src/ and
 * fails on those words. Code strings (class names, paths, keys, HTTP methods)
 * are not prose and are skipped; so are console.* arguments, which never
 * reach the page.
 */
const SRC = fileURLToPath(new URL("..", import.meta.url));

const BANNED: readonly [RegExp, string][] = [
  [/\bendpoints?\b/iu, "endpoint"],
  // "API keys" is the name of a (hidden) settings page, not an implementation
  // detail.
  [/\bAPI\b(?! keys?\b)/u, "API"],
  [/FastAPI/u, "FastAPI"],
  [/NEXT_PUBLIC_/u, "NEXT_PUBLIC_"],
  [/\broutes?\b/iu, "route"],
  [/\bPOST \//u, "POST /"],
  [/\bGET \//u, "GET /"],
];

/** Prose: starts with a capital letter and has more than one word. */
function isProse(text: string): boolean {
  const trimmed = text.trim();
  return /^[A-Z]/u.test(trimmed) && /\s/u.test(trimmed);
}

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      out.push(...sourceFiles(path));
    } else if (/\.tsx?$/u.test(name) && !/\.test\.tsx?$/u.test(name)) {
      out.push(path);
    }
  }
  return out;
}

function insideConsoleCall(node: ts.Node): boolean {
  for (let at: ts.Node | undefined = node.parent; at; at = at.parent) {
    if (
      ts.isCallExpression(at) &&
      ts.isPropertyAccessExpression(at.expression) &&
      ts.isIdentifier(at.expression.expression) &&
      at.expression.expression.text === "console"
    ) {
      return true;
    }
  }
  return false;
}

export function copyHits(fileName: string, source: string): string[] {
  const file = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.Latest,
    true,
    fileName.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const hits: string[] = [];
  const check = (node: ts.Node, text: string, jsx: boolean) => {
    if (!jsx && !isProse(text)) return;
    if (insideConsoleCall(node)) return;
    for (const [pattern, word] of BANNED) {
      if (pattern.test(text)) {
        const { line } = file.getLineAndCharacterOfPosition(node.getStart());
        hits.push(`${fileName}:${line + 1} "${word}": ${text.trim()}`);
      }
    }
  };
  const visit = (node: ts.Node) => {
    if (ts.isJsxText(node)) {
      check(node, node.text, true);
    } else if (
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node)
    ) {
      check(node, node.text, false);
    } else if (ts.isTemplateExpression(node)) {
      const text = [
        node.head.text,
        ...node.templateSpans.map((span) => span.literal.text),
      ].join("…");
      check(node, text, false);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return hits;
}

describe("UI copy", () => {
  it("never mentions endpoints, the API, env flags, routes or HTTP verbs", () => {
    const hits = sourceFiles(SRC).flatMap((path) =>
      copyHits(
        path.slice(SRC.length).replace(/^\//u, ""),
        readFileSync(path, "utf8"),
      ),
    );
    expect(hits).toEqual([]);
  });

  it("flags developer copy and lets code strings through", () => {
    const sample = [
      'const a = "There is no list endpoint for pending approvals.";',
      "const b = <p>Token totals are not exposed by FastAPI.</p>;",
      'const c = "Visible only when NEXT_PUBLIC_FEATURE_ADMIN=true.";',
      'const d = `Live status from GET /health for ${x}.`;',
      'const e = "That backend route is not available.";',
      'const f = "Sent with POST /chat.";',
      'const g = "Could not reach the API.";',
      'const ok1 = "/api/backend/projects";',
      'const ok2 = { method: "POST" };',
      'const ok3 = "text-muted-foreground route";',
      'const ok4 = "API keys";',
      'console.error("Stream event failed at the API endpoint");',
    ].join("\n");
    const words = copyHits("sample.tsx", sample).map(
      (hit) => /"([^"]+)":/u.exec(hit)?.[1],
    );
    expect(words).toEqual([
      "endpoint",
      "FastAPI",
      "NEXT_PUBLIC_",
      "GET /",
      "route",
      "POST /",
      "API",
    ]);
  });
});
