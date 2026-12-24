/**
 * Routes deletion-shaped bash tool calls through the shared harness filter so the
 * deletion policy lives in `src/nucleus_utils/harness/filters/safe-delete.ts`, not here.
 * This extension only pre-filters on deletion words, forwards the hook payload to
 * `nucleus utils harness decide-call pi`, and turns the verdict into a block, a confirmation prompt,
 * or an allow. It must not classify commands locally.
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawn } from "node:child_process";
import { approvalEnabled } from "./harness-approval.ts";
import { statusText } from "./shared/status-style.ts";

// A cheap routing predicate: the command must mention a deletion word before the
// runner is consulted. It never decides, so it stays permissive and leaves the
// CLI-subcommand cases (`git rm`, `brew rm`, and friends) to the shared policy.
const DELETION_WORD_RE = /\b(?:rm|del|rd|rmdir|erase|ri|unlink|shred|remove-item)\b/i;

export const DEFAULT_RUNNER_COMMAND = "nucleus";
export const DEFAULT_TIMEOUT_MS = 10_000;
const STATUS_KEY = "safe-delete";

export interface SpawnResult {
	readonly code: number | null;
	readonly signal: NodeJS.Signals | null;
	readonly stdout: string;
	readonly stderr: string;
	readonly timedOut: boolean;
	readonly error?: string;
}

export type SpawnFn = (
	command: string,
	args: readonly string[],
	stdin: string,
	timeoutMs: number,
) => Promise<SpawnResult>;

export interface RunnerOptions {
	readonly runnerCommand?: string;
	readonly runnerArgs?: readonly string[];
	readonly timeoutMs?: number;
	readonly spawnFn?: SpawnFn;
}

export interface SafeDeleteOptions extends RunnerOptions {
	readonly configPath?: string;
}

export interface Verdict {
	readonly decision: "allow" | "ask" | "deny";
	readonly raw: string;
	readonly reason: string;
	readonly stderr: string;
}

type Decision = Verdict["decision"];
const DECISIONS: readonly string[] = ["allow", "ask", "deny"];
const SOURCES: readonly string[] = [
	"prompt",
	"hermes",
	"all-timeouts",
	"resolver-error",
	"none",
];
const TIMED_OUT_SOURCES: readonly string[] = ["hermes", "prompt"];
const CONTRACT_KEYS: readonly string[] = [
	"version",
	"decision",
	"reason",
	"source",
	"timeouts",
	"timedOutSources",
];

function collectStream(stream: NodeJS.ReadableStream | null): Promise<string> {
	if (stream === null) {
		return Promise.resolve("");
	}
	return new Promise((resolve) => {
		let text = "";
		let settled = false;
		const settle = (): void => {
			if (settled) {
				return;
			}
			settled = true;
			resolve(text);
		};
		stream.setEncoding("utf8");
		stream.on("data", (chunk: string) => {
			text += chunk;
		});
		stream.on("end", settle);
		stream.on("error", settle);
		stream.on("close", settle);
	});
}

export const spawnHarnessFilter: SpawnFn = async (command, args, stdin, timeoutMs) => {
	return await new Promise<SpawnResult>((resolve) => {
		let settled = false;
		let timedOut = false;
		let timer: ReturnType<typeof setTimeout> | undefined;
		// WHY shell on Windows only: Windows exposes `nucleus` only as `nucleus.cmd`,
		// which child_process cannot execute without a shell. The runner command and
		// arguments are fixed constants and the hook payload travels on stdin, so no
		// agent input reaches the shell.
		const child = spawn(command, [...args], {
			stdio: ["pipe", "pipe", "pipe"],
			shell: process.platform === "win32",
			windowsHide: true,
		});
		const stdoutPromise = collectStream(child.stdout);
		const stderrPromise = collectStream(child.stderr);

		const finish = async (base: Omit<SpawnResult, "stdout" | "stderr">): Promise<void> => {
			if (settled) {
				return;
			}
			settled = true;
			if (timer !== undefined) {
				clearTimeout(timer);
			}
			const [stdout, stderr] = await Promise.all([stdoutPromise, stderrPromise]);
			resolve({ ...base, stdout, stderr });
		};

		child.on("error", (error: Error) => {
			void finish({ code: null, signal: null, timedOut, error: error.message });
		});
		child.on("close", (code, signal) => {
			void finish({ code, signal, timedOut });
		});

		if (timeoutMs > 0) {
			timer = setTimeout(() => {
				timedOut = true;
				child.kill("SIGKILL");
				// WHY destroy streams: on Windows with shell:true, kill reaches only the
				// direct cmd.exe child, and the Python grandchild can keep stdout/stderr
				// open so close never fires and the promise would hang past timeoutMs.
				child.stdout?.destroy();
				child.stderr?.destroy();
				void finish({ code: null, signal: null, timedOut: true });
			}, timeoutMs);
		}

		child.stdin.on("error", () => {
			// The child may exit before consuming stdin; stdout/stderr and close
			// still determine the verdict.
		});
		child.stdin.end(stdin);
	});
};

function parseVerdict(stdout: string): { decision: Decision; reason: string } | null {
	try {
		const doc = JSON.parse(stdout.trim().split("\n").pop()?.trim() ?? "") as Record<
			string,
			unknown
		>;
		if (typeof doc !== "object" || doc === null || Array.isArray(doc)) return null;
		// The schema sets additionalProperties: false, so an extra top-level field
		// makes the whole document unusable.
		if (Object.keys(doc).length !== CONTRACT_KEYS.length) return null;
		if (CONTRACT_KEYS.some((key) => !Object.prototype.hasOwnProperty.call(doc, key))) return null;
		if (doc["version"] !== 1) return null;
		if (!DECISIONS.includes(doc["decision"] as string)) return null;
		if (typeof doc["reason"] !== "string") return null;
		if (!SOURCES.includes(doc["source"] as string)) return null;
		const timeouts = doc["timeouts"];
		if (typeof timeouts !== "object" || timeouts === null || Array.isArray(timeouts)) return null;
		const bounds = timeouts as Record<string, unknown>;
		if (bounds["hermes"] !== 300 || bounds["prompt"] !== 600) return null;
		if (!Array.isArray(doc["timedOutSources"])) return null;
		if (!doc["timedOutSources"].every((name) => TIMED_OUT_SOURCES.includes(name as string))) return null;
		return { decision: doc["decision"] as Decision, reason: doc["reason"] as string };
	} catch {
		return null;
	}
}

export function hasDeletionWord(command: string): boolean {
	return DELETION_WORD_RE.test(command);
}

export function buildPayload(command: string): string {
	return JSON.stringify({ tool_name: "bash", tool_input: { command } });
}

export async function runHarnessFilter(
	command: string,
	options: RunnerOptions = {},
): Promise<Verdict> {
	const runnerCommand = options.runnerCommand ?? DEFAULT_RUNNER_COMMAND;
	const runnerArgs = options.runnerArgs ?? ["utils", "harness", "decide-call", "pi"];
	const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
	const spawnFn = options.spawnFn ?? spawnHarnessFilter;
	const result = await spawnFn(runnerCommand, runnerArgs, buildPayload(command), timeoutMs);

	const parsed = parseVerdict(result.stdout);
	if (parsed !== null && !result.timedOut) {
		return {
			decision: parsed.decision,
			raw: result.stdout.trim(),
			reason: parsed.reason,
			stderr: result.stderr.trim(),
		};
	}

	const details = [
		result.error ? `error: ${result.error}` : null,
		result.timedOut ? "timed out" : null,
		result.code !== null ? `exit: ${String(result.code)}` : null,
		result.signal !== null ? `signal: ${result.signal}` : null,
	]
		.filter((part): part is string => part !== null)
		.join(", ");
	const stderr = result.stderr.trim();
	const suffix = details.length > 0 ? ` (${details})` : "";
	return {
		decision: "ask",
		raw: `no decision document${suffix}`,
		reason: `no decision document${suffix}`,
		stderr,
	};
}

export interface SafeDeleteUi {
	hasUI: boolean;
	select?(message: string, options: string[]): Promise<string | undefined>;
	confirm?(title: string, message: string): Promise<boolean>;
	setStatus?(key: string, value: string | undefined): void;
}

function setStatus(ui: SafeDeleteUi, value: string | undefined): void {
	if (typeof ui.setStatus === "function") {
		ui.setStatus(STATUS_KEY, value);
	}
}


function verdictDetail(verdict: Verdict): string {
	return verdict.reason.trim();
}

function block(reason: string): { block: true; reason: string } {
	return { block: true, reason };
}

export function createSafeDeleteExtension(options: SafeDeleteOptions = {}): (pi: ExtensionAPI) => void {
	return function (pi: ExtensionAPI): void {
		pi.on("tool_call", async (event, ctx) => {
			if (event.toolName !== "bash") {
				return undefined;
			}

			const command = event.input.command;
			if (typeof command !== "string" || !hasDeletionWord(command)) {
				return undefined;
			}

			const verdict = await runHarnessFilter(command, options);
			const ui = ctx.ui as SafeDeleteUi;

			if (verdict.decision === "allow") {
				return undefined;
			}

			if (verdict.decision === "deny") {
				setStatus(ui, statusText("safe-delete: blocked", "error"));
				try {
					const detail = verdictDetail(verdict);
					return block(detail.length > 0
						? `Blocked by the safe-delete filter (deny). ${detail} Use safe-rm or rip2 instead.`
						: "Blocked by the safe-delete filter (deny). Use safe-rm or rip2 instead.");
				} finally {
					setStatus(ui, undefined);
				}
			}

			// WHY: harness-notify.enable (master) and harness-approval.enable both
			// gate every pi approval prompt, so disabling either leaves an ask
			// verdict unprompted instead of adding a confirm the user explicitly
			// turned off; deny still stands above.
			if (!approvalEnabled(options.configPath)) {
				return undefined;
			}

			setStatus(ui, statusText("safe-delete: confirmation required", "warning"));
			try {
				if (!ctx.hasUI) {
					const detail = verdictDetail(verdict);
					return block(detail.length > 0
						? `Blocked by the safe-delete filter (ask) and no confirmation UI is available. ${detail} Use safe-rm or rip2 instead.`
						: "Blocked by the safe-delete filter (ask) and no confirmation UI is available. Use safe-rm or rip2 instead.");
				}
				if (typeof ui.confirm === "function") {
					const detail = verdictDetail(verdict);
					const message = detail.length > 0
						? `Allow this command?\n\n${command}\n\nFilter: ${detail}`
						: `Allow this command?\n\n${command}`;
					const approved = await ui.confirm(
						"Safe-delete filter requires confirmation",
						message,
					);
					return approved ? undefined : block("Blocked by safe-delete extension");
				}
				if (typeof ui.select === "function") {
					const detail = verdictDetail(verdict);
					const message = detail.length > 0
						? `Safe-delete filter requires confirmation:\n\n  ${command}\n\nFilter: ${detail}\n\nAllow?`
						: `Safe-delete filter requires confirmation:\n\n  ${command}\n\nAllow?`;
					const choice = await ui.select(message, ["Allow", "Block"]);
					return choice === "Allow" ? undefined : block("Blocked by safe-delete extension");
				}
				const detail = verdictDetail(verdict);
				return block(detail.length > 0
					? `Blocked by the safe-delete filter (ask) and no confirmation UI is available. ${detail} Use safe-rm or rip2 instead.`
					: "Blocked by the safe-delete filter (ask) and no confirmation UI is available. Use safe-rm or rip2 instead.");
			} finally {
				setStatus(ui, undefined);
			}
		});
	};
}

export default createSafeDeleteExtension();
