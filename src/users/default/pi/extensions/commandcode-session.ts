/**
 * Command Code session header: the Provider API refuses requests without a
 * session id, and pi drops its own affinity headers on summarization requests
 * because those requests set `cacheRetention: "none"`. Compaction therefore
 * fails with `400 session_id_required` while ordinary turns succeed. This sets
 * the documented `CommandCode-Session-Id` header from the session id on every
 * request to a Command Code endpoint, summaries included.
 * See https://commandcode.ai/docs/provider#session-id.
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const SESSION_HEADER = "CommandCode-Session-Id";
export const COMMANDCODE_HOST = "api.commandcode.ai";
export const COMMANDCODE_PROVIDER = "commandcode";

export interface HeaderModel {
	readonly provider: string;
	readonly baseUrl: string;
}

/**
 * Command Code is matched by provider id or by the documented API host, so a
 * renamed provider that still points at the Provider API keeps the header.
 * An unparseable base URL is not Command Code.
 */
export function isCommandCodeModel(model: HeaderModel | undefined): boolean {
	if (model === undefined) return false;
	if (model.provider === COMMANDCODE_PROVIDER) return true;
	let host: string;
	try {
		host = new URL(model.baseUrl).host;
	} catch {
		return false;
	}
	return host === COMMANDCODE_HOST;
}

export default function (pi: ExtensionAPI): void {
	pi.on("before_provider_headers", (event, ctx) => {
		if (!isCommandCodeModel(ctx.model)) return;
		event.headers[SESSION_HEADER] = ctx.sessionManager.getSessionId();
	});
}
