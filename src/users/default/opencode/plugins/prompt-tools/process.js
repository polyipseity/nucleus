/**
 * Child-process launch helper for the prompt-tools plugin. Windows exposes
 * `nucleus` only as `nucleus.cmd`, which `child_process` cannot execute without
 * a shell; argv stays an array of fixed command tokens.
 */

import { spawn } from "node:child_process";

export function commandOptions(platform = process.platform) {
  // WHY shell on Windows only: Windows exposes `nucleus` only as `nucleus.cmd`,
  // which child_process cannot execute without a shell. Callers pass only fixed
  // command tokens in argv, so no free-form text reaches the shell command line.
  return { shell: platform === "win32", windowsHide: true };
}

export function spawnCommand(command, args, options = {}) {
  return spawn(command, [...args], { ...options, ...commandOptions() });
}
