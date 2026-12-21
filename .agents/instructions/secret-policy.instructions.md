---
description: "Use when adding, changing, or generating any secret stored in SOPS-encrypted files or referenced by environment-variable catalogs; covers password generation, prefix conventions, entropy requirements, and SOPS key declaration."
name: "Secret Policy"
applyTo: "src/secrets/**, src/nucleus/environment/env-secrets.json, src/nucleus/environment/env-secrets-sops.nix, src/nucleus/config/env-secrets.nix, src/nucleus_ai/configs/litellm/config.yml, src/nucleus_svc/daemons.py"
---

# Secret policy

## Password generation

Every service password (postgres, redis, litellm, etc.) is generated as:

```text
nuc-<64 chars base64>
```

- Prefix `nuc-` = nucleus. Not service-specific; applies to all secrets uniformly.
- 64 characters after the prefix (68 total). Shannon entropy ~6 bits/char over base64 -> ~384 bits total entropy, well above GitHub secret scanning Tier 3 threshold (>4.5 bits/char, >=16 chars) and NIST SP 800-63B service-account recommendations (32+ chars).
- Charset: `A-Za-z0-9+/=` (base64). No padding ambiguity; standard base64.
- Generation command:

```bash
printf 'nuc-%s\n' "$(openssl rand -base64 48 | tr -d '\n' | head -c 64)"
```

`openssl rand -base64 48` produces 64 base64 characters (32 bytes -> 44 base64 chars, padded to 48 with `=`; strip padding and take first 64). This yields 64 chars after `nuc-`.

## Secret key generation

Secret keys (signing, HMAC, encryption) use prefix `sk-nuc-`:

```text
sk-nuc-<64 chars base64>
```

- Same 64 chars base64 after `sk-nuc-` (68 total after prefix).
- Generation command:

```bash
printf 'sk-nuc-%s\n' "$(openssl rand -base64 48 | tr -d '\n' | head -c 64)"
```

- Consumers strip `sk-nuc-` prefix before passing bytes to crypto library.

## Storage

- Secrets are never plaintext in git. Store encrypted values in `src/secrets/system.yml` via `sops --set '["<key>"] "<value>"' src/secrets/system.yml`.
- Every secret key declared in `src/nucleus/environment/env-secrets.json` must exist as a plaintext key in `src/secrets/system.yml` (asserted by `env-secrets-sops.nix` via `missingSopsKeys`).
- `env-secrets.json` fields: `name`, `envVar`, `sopsSource` (`system`|`user`), `consumers[]`.

## Litellm database wiring

- `store_model_in_db` is NOT set; models remain declarative in `src/nucleus_ai/configs/litellm/config.yml`.
- `DATABASE_URL` is wired by `src/nucleus_svc/daemons.py` from `LITELLM_POSTGRES_*` env vars + `POSTGRES_PASSWORD` (SOPS secret `env_postgres_password`). It exists for DB-backed features (virtual keys, spend tracking), not model storage.
- Owner must replace the `env_postgres_password` placeholder in `src/secrets/system.yml` with a real `nuc-<64 chars>` value before `DATABASE_URL` can resolve at runtime.
