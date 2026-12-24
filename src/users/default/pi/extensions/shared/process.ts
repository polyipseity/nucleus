/**
 * Child-process launch helper shared by the pi extensions. Windows exposes
 * `nucleus` only as `nucleus.cmd`, which `child_process` cannot execute without
 * a shell; argv stays an array of fixed command tokens.
 */

import { spawn } from "node:child_process";
import type { ChildProcess, SpawnOptions } from "node:child_process";

export interface CommandOptions {
	readonly shell: boolean;
	readonly windowsHide: true;
}

export function commandOptions(
	platform: NodeJS.Platform = process.platform,
): CommandOptions {
	// WHY shell on Windows only: Windows exposes `nucleus` only as `nucleus.cmd`,
	// which child_process cannot execute without a shell. Callers pass only fixed
	// command tokens in argv, so no free-form text reaches the shell command line.
	return { shell: platform === "win32", windowsHide: true };
}

export function spawnCommand(
	command: string,
	args: readonly string[],
	options: SpawnOptions = {},
): ChildProcess {
	return spawn(command, [...args], {
		...options,
		...commandOptions(),
	});
}
