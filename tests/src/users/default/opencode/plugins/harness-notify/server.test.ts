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

  win32HostTest("launches the nucleus.cmd shim through the Windows shell", async () => {
    const root = mkdtempSync(join(tmpdir(), "harness-notify-cmd-"));
    try {
      const bin = join(root, "bin");
      mkdirSync(bin, { recursive: true });
      const marker = join(root, "marker.txt");
      writeFileSync(
        join(bin, "nucleus.cmd"),
        `@echo off\r\necho %* > "${marker}"\r\nexit /b 0\r\n`,
        { encoding: "utf8" },
      );
      const previousPath = process.env.PATH;
      process.env.PATH = previousPath === undefined ? bin : `${bin}${delimiter}${previousPath}`;
      try {
        const result = await execFileCommand("nucleus", ["utils", "copy-to-clipboard"], { timeout: 5000 });
        expect(result.stdout).toBe("");
        expect(readFileSync(marker, "utf8").trim()).toBe("utils copy-to-clipboard");

        const child = spawnCommand("nucleus", ["utils", "harness", "send-notification", "opencode", "done", "ok"], {
          detached: true,
          stdio: "ignore",
        });
        await new Promise<void>((resolve, reject) => {
          child.on("error", reject);
          child.on("close", () => resolve());
        });
        expect(readFileSync(marker, "utf8").trim()).toBe(
          "utils harness send-notification opencode done ok",
        );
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
  });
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
