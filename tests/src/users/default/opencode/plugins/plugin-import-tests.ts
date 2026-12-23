import { describe, expect, mock, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), "../../../../../..");

// The server plugin runs the shared resolver through execFile. A mock child
// process keeps this test on the typed document contract without a live broker.
const DENY_REASON = "all approval sources timed out (hermes 300s, prompt 600s)";
const DENY_DOCUMENT =
  `{"version":1,"decision":"deny","reason":"${DENY_REASON}","source":"all-timeouts","timeouts":{"hermes":300,"prompt":600},"timedOutSources":["hermes","prompt"]}`;
const DENY_WITH_EXTRA_KEY = `${DENY_DOCUMENT.slice(0, -1)},"extra":"unexpected"}`;
const ASK_DOCUMENT =
  '{"version":1,"decision":"ask","reason":"","source":"none","timeouts":{"hermes":300,"prompt":600},"timedOutSources":[]}';
let approvalStdout = DENY_DOCUMENT;
let approvalFile = "";
let approvalArgs: readonly string[] = [];
let approvalOptions: unknown;
type NotificationCall = { event: string; text: string };
let notificationCalls: NotificationCall[] = [];
let spawnOptions: unknown[] = [];

mock.module("node:child_process", () => ({
  execFile: (
    file: string,
    args: readonly string[],
    options: unknown,
    callback: (error: Error | null, stdout: string, stderr: string) => void,
  ) => {
    approvalFile = file;
    approvalArgs = args;
    approvalOptions = options;
    callback(null, `${approvalStdout}\n`, "");
  },
  spawn: (command: string, args: readonly string[], options: unknown) => {
    spawnOptions.push(options);
    if (
      command === "nucleus" &&
      args[0] === "utils" &&
      args[1] === "harness" &&
      args[2] === "send-notification"
    ) {
      notificationCalls.push({ event: String(args[4]), text: String(args[5]) });
    }
    return { on: () => {}, unref: () => {}, stdin: { on: () => {}, end: () => {} } };
  },
}));
const plugins = [
  {
    name: "harness-notify/server.js",
    path: join(repoRoot, "src/users/default/opencode/plugins/harness-notify/server.js"),
  },
  {
    name: "prompt-tools/tui.js",
    path: join(repoRoot, "src/users/default/opencode/plugins/prompt-tools/tui.js"),
  },
] as const;

function importSpecifiers(source: string): string[] {
  const specifiers: string[] = [];
  const fromPattern = /^import\s[\s\S]*?\sfrom\s+["']([^"']+)["'];?/gm;
  for (const match of source.matchAll(fromPattern)) {
    specifiers.push(match[1]);
  }
  const sideEffectPattern = /^import\s+["']([^"']+)["'];?/gm;
  for (const match of source.matchAll(sideEffectPattern)) {
    specifiers.push(match[1]);
  }
  return [...new Set(specifiers)];
}

describe("opencode v2 plugins", () => {
  test("a typed deny with an extra top-level key is not acted on", async () => {
    approvalStdout = DENY_WITH_EXTRA_KEY;
    notificationCalls = [];
    const replies: unknown[] = [];
    const { default: plugin } = await import(
      join(repoRoot, "src/users/default/opencode/plugins/harness-notify/server.js")
    );
    async function* events() {
      yield {
        type: "permission.asked",
        data: { id: "req-7", sessionID: "sess-7", action: "bash", message: "rm x" },
      };
    }
    const teardown = await plugin.setup({
      location: { directory: "/tmp/project" },
      event: { subscribe: events },
      permission: { reply: async (answer: unknown) => replies.push(answer) },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    await teardown();

    expect(replies).toEqual([]);
    expect(
      notificationCalls.some(
        (call) => call.event === "needs-input" && call.text.includes("no remote answer"),
      ),
    ).toBe(true);
  });

  test("an unanswered permission question emits one needs-input and no duplicate approval", async () => {
    approvalStdout = ASK_DOCUMENT;
    notificationCalls = [];
    const replies: unknown[] = [];
    const { default: plugin } = await import(
      join(repoRoot, "src/users/default/opencode/plugins/harness-notify/server.js")
    );
    async function* events() {
      yield {
        type: "permission.asked",
        data: { id: "req-9", sessionID: "sess-9", action: "bash", message: "rm x" },
      };
    }
    const teardown = await plugin.setup({
      location: { directory: "/tmp/project" },
      event: { subscribe: events },
      permission: { reply: async (answer: unknown) => replies.push(answer) },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    await teardown();

    expect(notificationCalls.map((call) => call.event)).toEqual(["needs-input"]);
    expect(notificationCalls[0]?.text).toContain(
      "permission requested — rm x (no remote answer)",
    );
    expect(replies).toEqual([]);
  });

  test("a typed deny reaches permission.reply as reject, not a local ask", async () => {
    approvalStdout = DENY_DOCUMENT;
    const replies: unknown[] = [];
    const { default: plugin } = await import(
      join(repoRoot, "src/users/default/opencode/plugins/harness-notify/server.js")
    );
    async function* events() {
      yield {
        type: "permission.asked",
        data: { id: "req-7", sessionID: "sess-7", action: "bash", message: "rm x" },
      };
    }
    const teardown = await plugin.setup({
      location: { directory: "/tmp/project" },
      event: { subscribe: events },
      permission: { reply: async (answer: unknown) => replies.push(answer) },
    });
    // The plugin starts its subscription without awaiting the first event.
    await new Promise((resolve) => setTimeout(resolve, 50));
    await teardown();

    expect(replies).toEqual([
      { sessionID: "sess-7", requestID: "req-7", decision: "reject" },
    ]);
    expect(approvalFile).toBe("nucleus");
    expect(approvalArgs).toEqual([
      "utils",
      "harness",
      "request-approval",
      "opencode",
      "bash",
      "project — rm x",
    ]);
  });

  test("a typed deny notifies with the resolver reason and does not fall back to ask", async () => {
    approvalStdout = DENY_DOCUMENT;
    notificationCalls = [];
    const replies: unknown[] = [];
    const { default: plugin } = await import(
      join(repoRoot, "src/users/default/opencode/plugins/harness-notify/server.js")
    );
    async function* events() {
      yield {
        type: "permission.asked",
        data: { id: "req-7", sessionID: "sess-7", action: "bash", message: "rm x" },
      };
    }
    const teardown = await plugin.setup({
      location: { directory: "/tmp/project" },
      event: { subscribe: events },
      permission: { reply: async (answer: unknown) => replies.push(answer) },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    await teardown();

    const approvals = notificationCalls.filter((call) => call.event === "approval");
    expect(approvals).toHaveLength(1);
    expect(approvals[0]?.text).toContain(DENY_REASON);
    expect(notificationCalls.some((call) => call.text.includes("no remote answer"))).toBe(false);
    expect(replies).toEqual([
      { sessionID: "sess-7", requestID: "req-7", decision: "reject" },
    ]);
  });

  test("spawn and execFile launches apply Windows-aware options", async () => {
    approvalStdout = DENY_DOCUMENT;
    notificationCalls = [];
    approvalOptions = undefined;
    spawnOptions = [];
    const { default: plugin } = await import(
      join(repoRoot, "src/users/default/opencode/plugins/harness-notify/server.js")
    );
    async function* events() {
      yield {
        type: "permission.asked",
        data: { id: "req-7", sessionID: "sess-7", action: "bash", message: "rm x" },
      };
    }
    const teardown = await plugin.setup({
      location: { directory: "/tmp/project" },
      event: { subscribe: events },
      permission: { reply: async () => {} },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    await teardown();

    expect(approvalOptions).toMatchObject({
      shell: process.platform === "win32",
      windowsHide: true,
    });
    expect(spawnOptions.length).toBeGreaterThan(0);
    for (const options of spawnOptions) {
      expect(options).toMatchObject({
        shell: process.platform === "win32",
        windowsHide: true,
      });
    }
  });

  for (const plugin of plugins) {
    test(`${plugin.name} imports, exports a default plugin, and uses only node: or local plugin specifiers`, async () => {
      const mod = await import(plugin.path);
      expect(mod.default).toBeDefined();
      const isFunction = typeof mod.default === "function";
      const isPluginObject = typeof mod.default === "object" && mod.default !== null && typeof mod.default.setup === "function";
      expect(isFunction || isPluginObject).toBe(true);

      const source = readFileSync(plugin.path, "utf8");
      const specifiers = importSpecifiers(source);
      expect(specifiers.length).toBeGreaterThan(0);
      for (const specifier of specifiers) {
        if (specifier.startsWith("./")) {
          expect(existsSync(join(dirname(plugin.path), specifier))).toBe(true);
        } else {
          expect(specifier.startsWith("node:")).toBe(true);
        }
      }
    });
  }
});
