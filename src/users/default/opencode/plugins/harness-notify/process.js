/**
 * Child-process launch helper for the harness-notify plugin. Windows exposes
 * `nucleus` only as `nucleus.cmd`, which `child_process` cannot execute without
 * a shell; argv stays an array of fixed command tokens and validated identifiers,
 * while free-form hook text travels on stdin.
 */

import { execFile, spawn } from "node:child_process";

export function commandOptions(platform = process.platform) {
  // WHY shell on Windows only: Windows exposes `nucleus` only as `nucleus.cmd`,
  // which child_process cannot execute without a shell. Callers pass only fixed
  // command tokens and validated identifiers in argv; free-form text travels on
  // stdin, so no model or agent text reaches the shell command line.
  return { shell: platform === "win32", windowsHide: true };
}

export function spawnCommand(command, args, options = {}) {
  const { input, ...spawnOptions } = options;
  // WHY drop detached on Windows: cmd.exe launched with DETACHED_PROCESS breaks
  // stdio pipe inheritance to external commands, so the shim's Python process
  // would not receive the stdin payload.
  const platformOptions =
    process.platform === "win32" ? { ...spawnOptions, detached: false } : spawnOptions;
  const child = spawn(command, [...args], { ...platformOptions, ...commandOptions() });
  if (input !== undefined) {
    if (!child.stdin) {
      throw new Error("spawnCommand input requires a piped stdin");
    }
    // WHY ignore stdin errors: notifications are best effort, and the child may
    // close stdin before the payload is written (EPIPE).
    child.stdin.on("error", () => {});
    child.stdin.end(input);
  }
  return child;
}

export function execFileCommand(command, args, options = {}) {
  const { input, ...execOptions } = options;
  return new Promise((resolve, reject) => {
    let settled = false;
    const settle = (error, stdout, stderr) => {
      if (settled) return;
      settled = true;
      if (error) {
        reject(error);
        return;
      }
      resolve({ stdout, stderr });
    };
    const child = execFile(command, [...args], { ...execOptions, ...commandOptions() }, (error, stdout, stderr) => {
      settle(error, stdout, stderr);
    });
    if (input === undefined) return;
    if (!child.stdin) {
      settle(new Error("execFileCommand input requires a piped stdin"));
      return;
    }
    child.stdin.on("error", (error) => settle(error));
    try {
      child.stdin.end(input);
    } catch (error) {
      settle(error);
    }
  });
}
