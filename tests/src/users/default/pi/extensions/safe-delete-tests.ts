import { expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	createSafeDeleteExtension,
	runHarnessFilter,
} from "../../../../../../src/users/default/pi/extensions/safe-delete.ts";

const HANG_GUARD_MS = 2_000;
const RUNNER_TIMEOUT_MS = 1_000;
const SLEEPER_TIMEOUT_MS = 500;

const TYPED_ASK = JSON.stringify({
	version: 1,
	decision: "ask",
	reason: "no approval sources enabled",
	source: "none",
	timeouts: { hermes: 300, prompt: 600 },
	timedOutSources: [],
});
const TYPED_DENY = JSON.stringify({
	version: 1,
	decision: "deny",
	reason: "native path deletion",
	source: "none",
	timeouts: { hermes: 300, prompt: 600 },
	timedOutSources: [],
});

type ToolCallHandler = (
	event: { toolName: string; input: { command: string } },
	ctx: unknown,
) => Promise<{ block?: boolean; reason?: string } | undefined>;

function approvalConfig(value: boolean): { root: string; configPath: string } {
	const root = mkdtempSync(join(tmpdir(), "nucleus-safe-delete-"));
	const configPath = join(root, "config.json");
	writeFileSync(
		configPath,
		JSON.stringify({ "harness-notify": { enable: true }, "harness-approval": { enable: value } }),
	);
	return { root, configPath };
}

function loadHandler(
	configPath: string,
	stdout: string,
): ToolCallHandler {
	let handler: ToolCallHandler | undefined;
	const pi = {
		on: (name: string, registered: unknown) => {
			if (name === "tool_call") handler = registered as ToolCallHandler;
			return () => {};
		},
	};
	createSafeDeleteExtension({
		configPath,
		spawnFn: async () => ({
			code: 0,
			signal: null,
			stdout: `${stdout}\n`,
			stderr: "",
			timedOut: false,
		}),
	})(pi as never);
	if (handler === undefined) throw new Error("no tool_call handler registered");
	return handler;
}

const deletionEvent = { toolName: "bash", input: { command: "rm -rf build" } };

test("a missing runner settles promptly and asks with the spawn error", async () => {
	const missing = join(tmpdir(), `nucleus-missing-runner-${process.pid}-${Date.now()}`);
	let guard: ReturnType<typeof setTimeout> | undefined;
	const failOnHang = new Promise<never>((_, reject) => {
		guard = setTimeout(
			() => reject(new Error("runHarnessFilter hung on a failed spawn")),
			HANG_GUARD_MS,
		);
	});
	try {
		const verdict = await Promise.race([
			runHarnessFilter("rm -rf build", { runnerCommand: missing, timeoutMs: RUNNER_TIMEOUT_MS }),
			failOnHang,
		]);
		expect(verdict.decision).toBe("ask");
		expect(verdict.reason).toContain("no decision document");
		expect(verdict.raw).toBe(verdict.reason);
		if (process.platform === "win32") {
			// WHY: cmd.exe runs for the missing command and reports a non-zero exit,
			// while POSIX spawn fails before the process starts with an error event.
			expect(verdict.reason).toMatch(/exit: [1-9][0-9]*/);
		} else {
			expect(verdict.reason).toContain("error:");
			expect(verdict.reason).toContain(missing);
		}
	} finally {
		if (guard !== undefined) {
			clearTimeout(guard);
		}
	}
});

test("a timed-out runner settles promptly and asks with a timeout reason", async () => {
	const runner =
		process.platform === "win32"
			? { runnerCommand: "ping", runnerArgs: ["-n", "5", "127.0.0.1"] }
			: { runnerCommand: "sleep", runnerArgs: ["5"] };
	let guard: ReturnType<typeof setTimeout> | undefined;
	const failOnHang = new Promise<never>((_, reject) => {
		guard = setTimeout(
			() => reject(new Error("runHarnessFilter hung past its timeout")),
			HANG_GUARD_MS,
		);
	});
	try {
		const verdict = await Promise.race([
			runHarnessFilter("rm -rf build", {
				runnerCommand: runner.runnerCommand,
				runnerArgs: runner.runnerArgs,
				timeoutMs: SLEEPER_TIMEOUT_MS,
			}),
			failOnHang,
		]);
		expect(verdict.decision).toBe("ask");
		expect(verdict.reason).toContain("no decision document");
		expect(verdict.reason).toContain("timed out");
		expect(verdict.raw).toBe(verdict.reason);
	} finally {
		if (guard !== undefined) {
			clearTimeout(guard);
		}
	}
});

test("a timed-out result with a parseable document still asks", async () => {
	const stdout = JSON.stringify({
		version: 1,
		decision: "allow",
		reason: "runner allowed",
		source: "hermes",
		timeouts: { hermes: 300, prompt: 600 },
		timedOutSources: [],
	});
	const verdict = await runHarnessFilter("rm -rf build", {
		timeoutMs: RUNNER_TIMEOUT_MS,
		spawnFn: async () => ({
			code: null,
			signal: null,
			stdout,
			stderr: "",
			timedOut: true,
		}),
	});
	expect(verdict.decision).toBe("ask");
	expect(verdict.reason).toContain("timed out");
});

test("the approval enable switch false leaves ask confirmations unprompted", async () => {
	const { root, configPath } = approvalConfig(false);
	try {
		const handler = loadHandler(configPath, TYPED_ASK);
		let confirmCalls = 0;
		const result = await handler(deletionEvent, {
			hasUI: true,
			ui: {
				confirm: async () => {
					confirmCalls += 1;
					return false;
				},
			},
		});
		expect(result).toBeUndefined();
		expect(confirmCalls).toBe(0);
	} finally {
		rmSync(root, { recursive: true, force: true });
	}
});

test("the approval enable switch true keeps ask confirmations", async () => {
	const { root, configPath } = approvalConfig(true);
	try {
		const handler = loadHandler(configPath, TYPED_ASK);
		let confirmCalls = 0;
		const result = await handler(deletionEvent, {
			hasUI: true,
			ui: {
				confirm: async () => {
					confirmCalls += 1;
					return false;
				},
			},
		});
		expect(result).toEqual({ block: true, reason: "Blocked by safe-delete extension" });
		expect(confirmCalls).toBe(1);
	} finally {
		rmSync(root, { recursive: true, force: true });
	}
});

test("the approval enable switch false still blocks filter denies", async () => {
	const { root, configPath } = approvalConfig(false);
	try {
		const handler = loadHandler(configPath, TYPED_DENY);
		let confirmCalls = 0;
		const result = await handler(deletionEvent, {
			hasUI: true,
			ui: {
				confirm: async () => {
					confirmCalls += 1;
					return true;
				},
			},
		});
		expect(result?.block).toBe(true);
		expect(result?.reason).toContain("Blocked by the safe-delete filter (deny).");
		expect(result?.reason).toContain("native path deletion");
		expect(confirmCalls).toBe(0);
	} finally {
		rmSync(root, { recursive: true, force: true });
	}
});
