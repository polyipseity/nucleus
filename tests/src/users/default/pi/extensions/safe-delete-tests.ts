import { expect, test } from "bun:test";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runHarnessFilter } from "../../../../../../src/users/default/pi/extensions/safe-delete.ts";

const HANG_GUARD_MS = 2_000;
const RUNNER_TIMEOUT_MS = 1_000;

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
			expect(verdict.reason).toContain("exit:");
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
