import { describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { nucleusUserRoot } from "../../../../../../../src/users/default/opencode/plugins/harness-notify/server.js";
import {
  commandOptions,
  execFileCommand,
  spawnCommand,
} from "../../../../../../../src/users/default/opencode/plugins/harness-notify/process.js";

const win32HostTest = test.skipIf(process.platform !== "win32");

type ShimMarkers = {
  readonly argsMarker: string;
  readonly stdinMarker: string;
};

async function withWindowsShim(run: (markers: ShimMarkers) => Promise<void>): Promise<void> {
  const root = mkdtempSync(join(tmpdir(), "harness-notify-cmd-"));
  try {
    const bin = join(root, "bin");
    mkdirSync(bin, { recursive: true });
    const argsMarker = join(root, "args.txt");
    const stdinMarker = join(root, "stdin.txt");
    writeFileSync(
      join(bin, "nucleus.cmd"),
      `@echo off\r\necho %* > "${argsMarker}"\r\nfindstr "^" > "${stdinMarker}"\r\nexit /b 0\r\n`,
      { encoding: "utf8" },
    );
    const previousPath = process.env.PATH;
    process.env.PATH = previousPath === undefined ? bin : `${bin}${delimiter}${previousPath}`;
    try {
      await run({ argsMarker, stdinMarker });
    } finally {
      if (previousPath === undefined) {
        delete process.env.PATH;
      } else {
        process.env.PATH = previousPath;
      }
    }
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

describe("process helper", () => {
  test("sets shell only on Windows and hides Windows consoles", () => {
    expect(commandOptions("win32")).toEqual({ shell: true, windowsHide: true });
    expect(commandOptions("darwin")).toEqual({ shell: false, windowsHide: true });
    expect(commandOptions("linux")).toEqual({ shell: false, windowsHide: true });
  });

  test("execFileCommand rejects when the command fails", async () => {
    await expect(
      execFileCommand("nucleus-missing-command-for-test", [], { timeout: 5000 }),
    ).rejects.toBeInstanceOf(Error);
  });

  // WHY 30s test timeout: keep it above the 20s execFile child timeout.
  win32HostTest(
    "execFileCommand launches the nucleus.cmd shim through the Windows shell",
    async () => {
      await withWindowsShim(async ({ argsMarker, stdinMarker }) => {
        // WHY trailing CRLF: findstr does not match an unterminated final line,
        // so the payload ends in CRLF.
        const approvalPayload = `${JSON.stringify({
          tool: "bash & calc",
          summary: "project | rm x",
        })}\r\n`;
        const result = await execFileCommand(
          "nucleus",
          ["utils", "harness", "request-approval", "opencode"],
          { input: approvalPayload, timeout: 20000 },
        );
        expect(result.stdout).toBe("");
        expect(readFileSync(argsMarker, "utf8").trim()).toBe(
          "utils harness request-approval opencode",
        );
        expect(JSON.parse(readFileSync(stdinMarker, "utf8").trim())).toEqual({
          tool: "bash & calc",
          summary: "project | rm x",
        });
      });
    },
    30000,
  );

  win32HostTest(
    "spawnCommand launches the nucleus.cmd shim through the Windows shell",
    async () => {
      await withWindowsShim(async ({ argsMarker, stdinMarker }) => {
        // WHY trailing CRLF: findstr does not match an unterminated final line,
        // so the payload ends in CRLF.
        const notificationPayload = `${JSON.stringify({
          message: "project & message | more",
        })}\r\n`;
        const child = spawnCommand(
          "nucleus",
          ["utils", "harness", "send-notification", "opencode", "done"],
          {
            detached: true,
            stdio: ["pipe", "ignore", "ignore"],
            input: notificationPayload,
          },
        );
        await new Promise<void>((resolve, reject) => {
          child.on("error", reject);
          child.on("close", () => resolve());
        });
        expect(readFileSync(argsMarker, "utf8").trim()).toBe(
          "utils harness send-notification opencode done",
        );
        expect(JSON.parse(readFileSync(stdinMarker, "utf8").trim())).toEqual({
          message: "project & message | more",
        });
      });
    },
    30000,
  );
});

describe("nucleusUserRoot", () => {
  test("derives platform-specific nucleus user roots", () => {
    expect(nucleusUserRoot("darwin", {}, () => "/Users/test")).toBe(
      "/Users/test/Library/Application Support/nucleus",
    );
    expect(
      nucleusUserRoot(
        "win32",
        { LOCALAPPDATA: "C:\\Users\\test\\AppData\\Local" },
        () => "C:\\Users\\test",
      ),
    ).toBe("C:\\Users\\test\\AppData\\Local\\nucleus");
    expect(nucleusUserRoot("linux", {}, () => "/home/test")).toBe(
      "/home/test/.local/share/nucleus",
    );
  });

  test("win32 without LOCALAPPDATA falls back to AppData Local nucleus", () => {
    expect(nucleusUserRoot("win32", {}, () => "C:\\Users\\test")).toBe(
      "C:\\Users\\test\\AppData\\Local\\nucleus",
    );
    expect(nucleusUserRoot("win32", { LOCALAPPDATA: "" }, () => "C:\\Users\\test")).toBe(
      "C:\\Users\\test\\AppData\\Local\\nucleus",
    );
  });
});
