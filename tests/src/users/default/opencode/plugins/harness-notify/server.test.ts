import { describe, expect, test } from "bun:test";
import { nucleusUserRoot } from "../../../../../../../src/users/default/opencode/plugins/harness-notify/server.js";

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
