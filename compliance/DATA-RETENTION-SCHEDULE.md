# Fiduciary — Data Retention Schedule

**Scope:** every distinct data class stored by `portfolio-api`, verified against the actual code
(`audit.py`, `auth.py`, `store.py`, `app.py`, `knowledge.py`) rather than assumed. Where retention
is genuinely open-ended today, that is stated plainly as a gap, not glossed over — a household app
holding financial PII should still have a deliberate answer for "how long does this live and why,"
even where the honest current answer is "until the operator deletes it."

Controls: ISO/IEC 27001:2022 **A.8.10** (Information deletion); NIST SP 800-53 **SI-12**
(information management and retention), **AU-11** (audit record retention); SOC 2 (2017 TSC)
**CC6.5**, Privacy **P4**.

| Data class | Current retention | Disposal mechanism | Rationale |
|---|---|---|---|
| Security audit log events (`audit.py`) | 365 days (`AUDIT_RETENTION_DAYS`, configurable) | Automated daily background job (`purge_expired`/`start_retention_thread`) deletes the oldest contiguous prefix past the window and re-anchors the hash chain; the purge itself is logged as its own `audit.retention.purged` event | Long enough to investigate a slow-burn incident, short enough to bound storage and reduce the value of the log as a target; disposal is itself evidenced, not a silent DELETE |
| Session cookies | 30 days (`SESSION_MAX_AGE_DAYS`, configurable) | Cookie expiry + server-side session-store lifetime | Balances re-login friction against the exposure window of a stolen session |
| Encryption keys (Fernet keyring, audit HMAC key) | Indefinite — every key version ever issued is retained forever by design | None (deliberate) | Envelope encryption requires old key versions to remain available to decrypt data that was never re-encrypted under a newer key (SEC-3); deleting an old key version would make its ciphertext permanently unrecoverable |
| Recovery keys (account recovery, per-account) | The raw key is never stored at all — shown once at creation/regeneration, only its Argon2 hash persists | N/A — nothing to dispose of; regenerating one immediately invalidates the prior hash | Matches how the password itself is handled; the "secret" is never at rest in a form an attacker with DB access could use directly |
| Financial config & snapshots (policy, retirement config, accounts, insurance, scanner, etc. — `store.py` Stage A/B) | Indefinite — this is the app's working data, meant to persist for the life of the account | Manual only (edited or cleared by the user through the app's own UI) | This is the actual product data the household relies on; there is no "expiry" concept that would make sense here, unlike a security log |
| Chat transcripts (`chat.db`) | Indefinite per session until the user deletes that session | Manual only (per-session delete in the CHAT tab) | May contain sensitive financial context discussed with the Fiduciary/Strategist personas; **flagged gap** — no automatic expiry exists yet, unlike the audit log |
| Saved notes (`notes.db`) | Indefinite until an administrator deletes the note | Manual only (DELETE in the CHAT tab's notes viewer); a reminder is sent once per revisit date and then never again | The owner's own record of a decision and its reasoning; **flagged gap** — no automatic expiry, not removed when the originating chat is deleted, not in the DSAR export |
| Chat summaries (`chat.db`, `sessions.summary`) | Same as the chat session it belongs to | Deleted together with the session (per-session delete in the CHAT tab) | Derived from the transcript, so it follows the transcript's lifetime; no separate disposal needed |
| Filed tax-return figures (`tax-returns.json`) | Indefinite until an administrator deletes the year | Manual only (DELETE in PLAN > FILED RETURNS); an unconfirmed draft is removed by DISCARD or replaced by the next extraction of that year | The owner's own filed figures; the source PDF lives in the vault and is deleted there separately; **flagged gap** — no automatic expiry |
| Private holdings (`private-holdings.json`) | Indefinite until an administrator removes the holding | Manual only (REMOVE in HOLDINGS > PRIVATE HOLDINGS); the filing list is overwritten at each daily check | The owner's own record of a private investment (name, shares, price paid, fees) and public SEC filing metadata; **flagged gap** — no automatic expiry |
| Interface preferences (`prefs.db`) | Until the account is deleted or the user resets the layout | `prefs.delete_user` on account reset/removal; RESET LAYOUT / RESET COLUMN WIDTHS for individual items | Low sensitivity apart from saved calculator inputs (which can include a salary); encrypted anyway |
| Value/price history, Strategist run log (`store.py` typed tables) | Indefinite (2026-07-24 migration moved these off an in-memory trim-on-write scheme into real tables); `STRAT_RUN_LOG_MAX`/`limit` params now only cap what's *returned* by an API call, not what's stored | Manual only | Historical performance/decision data is valuable to keep for the app's own trend analysis; no PII-specific reason to expire it, but see the "flagged gaps" note below |
| Verifier log (`VERIFIER_LOG_MAX`) | Capped by line COUNT (1000 lines), not by time | Oldest lines silently dropped once the cap is exceeded | Operational debug log, not a compliance-relevant record — count-based capping is appropriate here |
| On-demand research cache | Capped by ticker COUNT (last 20), not by time | Oldest ticker's cache entry dropped once the cap is exceeded | Pure performance cache, no retention-sensitive content |
| Knowledge/RAG documents (`knowledge/` folder + vector index) | Indefinite until the user removes the source file | Manual only — incremental reindex drops a document's chunks/vectors once its source file is deleted | User-curated reference material (e.g. an IPS); the user IS the retention decision-maker for their own uploaded documents |
| TLS certificates & private keys | Indefinite until explicitly rotated or cleared | Manual (`/api/tls/clear`, cert regeneration/import, ACME renewal) | Standard operational lifecycle, not a data-privacy retention question |
| Document vault files (`/data/vault`, `vault_items`) | Until the household deletes the item | Delete = crypto-shred (wrapped key dropped, ciphertext blob removed, row tombstoned) | Estate/identity documents are kept on purpose; disposal is the owner's decision |
| Emergency-access requests (`emergency_requests`) | Indefinite | None built (small rows; audit value outweighs minimisation) | Evidence of who asked for emergency access and what was decided; the matching audit events follow the audit retention above |
| Emergency Kit temp file (`/data/tmp/kit-*.zip`) | Until downloaded once, 10 minutes, or the next restart — whichever is first | Deleted after the single permitted download; token expiry; startup sweep | A decrypted-content-adjacent artifact should not linger on the server; the admin-held copy is outside this app's control |
| Plaid access tokens + item list (`plaid_items.json`) | Until the institution is removed in SETTINGS → ACCOUNTS → Plaid | REMOVE → `/item/remove` at Plaid (stops billing) then the local token is deleted; a failed remove is kept so it can be retried | A live token keeps Plaid syncing (and billing) the institution, so it should not outlive the household's use of it |

## Flagged gaps (honest, not yet remediated)

1. **Chat transcripts have no automatic expiry.** Given they can contain sensitive financial
   context, a time-based or count-based automatic disposal (mirroring the audit log's pattern)
   would close this gap. Not yet built.
2. **Saved notes (and their link to chats and exports).** Notes have no automatic expiry, survive deletion of the chat they were saved from (by design: a note is the owner's record), and are not part of the DSAR export (`GET /api/privacy/export`); an erasure request must delete them through the notes viewer. Not yet built: include notes in the export and offer optional expiry.
3. **No formal per-data-class retention *policy document* existed before this schedule** — the
   behaviors above were each independently reasonable engineering decisions made at different
   times, not derived from a single stated retention policy. This document is the first pass at
   making that policy explicit and consistent; SEC-8 (privacy program) will extend it with a
   DSAR-driven delete workflow that can act across every row above from one place.

---
*Companion documents: `compliance/RISK-REGISTER.md`, `compliance/STATEMENT-OF-APPLICABILITY.md`
(see A.8.10), `compliance/IR-RUNBOOK.md`.*
