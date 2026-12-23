/**
 * Child-process launch helper for the Claude prompt-tools hook. Windows exposes
 * `nucleus` only as `nucleus.cmd`, which `child_process` cannot execute without
 * a shell; argv stays an array of fixed command tokens.
 */

import { execFile } from "node:child_process";

export function commandOptions(platform = process.platform) {
  // WHY shell on Windows only: Windows exposes `nucleus` only as `nucleus.cmd`,
  // which child_process cannot execute without a shell. Callers pass only fixed
  // command tokens in argv, so no free-form text reaches the shell command line.
  return { shell: platform === "win32", windowsHide: true };
}

export function execFileCommand(command, args, options = {}) {
  return new Promise((resolve, reject) => {
    execFile(command, [...args], { ...options, ...commandOptions() }, (error, stdout, stderr) => {
      if (error) {
        reject(error);
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}
