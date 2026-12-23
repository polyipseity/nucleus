/**
 * Child-process launch helper for the harness-notify plugin. Windows exposes
 * `nucleus` only as `nucleus.cmd`, which `child_process` cannot execute without
 * a shell; argv stays an array so every launch keeps its fixed arguments.
 */

import { execFile, spawn } from "node:child_process";

export function commandOptions(platform = process.platform) {
  // WHY shell on Windows only: Windows exposes `nucleus` only as `nucleus.cmd`,
  // which child_process cannot execute without a shell. The command and argv are
  // fixed constants at each call site.
  return { shell: platform === "win32", windowsHide: true };
}

export function spawnCommand(command, args, options = {}) {
  return spawn(command, [...args], { ...options, ...commandOptions() });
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
