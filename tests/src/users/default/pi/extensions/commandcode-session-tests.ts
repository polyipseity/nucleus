// Cases for the Command Code session-header extension: which requests it claims,
// and that the header it sets is the documented one, filled from the session id.
// The extension's only side effect is registering one provider-header handler, so
// a fake pi captures it and each case calls it with its own context.

import { describe, expect, test } from "bun:test";
import commandcodeSession, {
  COMMANDCODE_HOST,
  isCommandCodeModel,
  SESSION_HEADER,
} from "../../../../../../src/users/default/pi/extensions/commandcode-session.ts";

const SESSION_ID = "01a2bf23-aaa2-70d4-a75b-890cae681c4a";

type ExtensionApi = Parameters<typeof commandcodeSession>[0];

interface HeaderEvent {
  readonly headers: Record<string, string | null>;
}

type HeadersHandler = (event: HeaderEvent, ctx: unknown) => void;

function capturedHandler(): HeadersHandler {
  let captured: HeadersHandler | undefined;
  const on = (name: string, handler: HeadersHandler): void => {
    if (name === "before_provider_headers") captured = handler;
  };
  // WHY the cast: the fake implements the one method the extension registers, and
  // ExtensionAPI's `on` is overloaded per event name, which a minimal fake cannot satisfy.
  commandcodeSession({ on } as unknown as ExtensionApi);
  if (captured === undefined) throw new Error("no before_provider_headers handler registered");
  return captured;
}

function headersFor(context: unknown): Record<string, string | null> {
  const event: HeaderEvent = { headers: {} };
  capturedHandler()(event, context);
  return event.headers;
}

function context(provider: string, baseUrl: string) {
  return { model: { provider, baseUrl }, sessionManager: { getSessionId: () => SESSION_ID } };
}

describe("isCommandCodeModel", () => {
  test("matches the documented provider id", () => {
    expect(isCommandCodeModel({ provider: "commandcode", baseUrl: "https://example.invalid/v1" })).toBe(true);
  });

  test("matches the documented API host under another provider id", () => {
    expect(isCommandCodeModel({ provider: "renamed", baseUrl: `https://${COMMANDCODE_HOST}/provider/v1` })).toBe(true);
  });

  test("leaves other endpoints alone", () => {
    expect(isCommandCodeModel({ provider: "openai", baseUrl: "https://api.openai.com/v1" })).toBe(false);
    expect(
      isCommandCodeModel({ provider: "lookalike", baseUrl: `https://${COMMANDCODE_HOST}.example.invalid/v1` }),
    ).toBe(false);
  });

  test("treats an unparseable base URL as not Command Code", () => {
    expect(isCommandCodeModel({ provider: "broken", baseUrl: "not a url" })).toBe(false);
  });

  test("treats an absent model as not Command Code", () => {
    expect(isCommandCodeModel(undefined)).toBe(false);
  });
});

describe("before_provider_headers", () => {
  test("sets the documented session header from the session id", () => {
    const headers = headersFor(context("commandcode", "https://api.commandcode.ai/provider/v1"));
    expect(headers[SESSION_HEADER]).toBe(SESSION_ID);
  });

  test("adds it where a summarization request carries no other session header", () => {
    const headers = headersFor(context("commandcode", "https://api.commandcode.ai/provider/v1"));
    expect(headers["x-session-affinity"]).toBeUndefined();
    expect(headers.session_id).toBeUndefined();
  });

  test("does not touch other providers", () => {
    expect(headersFor(context("openai", "https://api.openai.com/v1"))).toEqual({});
  });
});
