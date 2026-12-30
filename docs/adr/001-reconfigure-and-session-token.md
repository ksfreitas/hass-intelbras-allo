# ADR-001: Offer an existing session as a second way to sign in, and change sessions with a reconfigure flow

**Status:** Accepted
**Date:** 2026-12-30
**Feature:** reconfigure-and-session-token
**Spec:** [Archived spec](../../specs/archived/reconfigure-and-session-token/spec.md)

## Context

- The only way to change the account or password of an entry was to remove the integration and add it again, losing entity customizations.
- Some users already hold a session and do not want a new sign-in, because the cloud may allow only one session per account.
- A session is three values: server, user ID and token. The user ID cannot be derived from the token, and the server is normally found from the e-mail.

## Decision

- Setup, reconfigure and reauthentication start with the same menu: e-mail and password, or session token (user ID, token, server).
- Reconfigure and reauthentication keep the entry, its options and its serial number. The new session must be able to read that doorbell, and an account that lists only other devices is refused.
- The entry data is replaced, not merged, so a token session drops the e-mail, country and phone code.
- A typed server must be under `cloudedge360.com` or be the one already saved, because the token is sent to it.
- A typed token is probed with the push settings call, because the device list hides rejections.

## Alternatives Considered

- Ask only for the token: not possible, every authenticated call also needs the user ID and the server.
- Keep the password form as the first step and add a token checkbox: rejected to keep one clear form per method, at the cost of one extra click.
- Put the account fields in the options flow: rejected, Home Assistant has a reconfigure flow for this.
- Restrict the server returned by the vendor region lookup to the same domain: not done, the value comes from the vendor over HTTPS and restricting it could break a region that uses another domain.

## Consequences

- Entry data may have no e-mail; code must not assume it does. The schema version stays 1.
- The flow has no Home Assistant test harness in the repository; its tests build the flow object directly.

## Non-Obvious Constraints

- Signing in with a password may invalidate the token in use.
- Live notifications use the user ID as the MQTT client id, so two installations sharing one session would likely disconnect each other (inferred, not tested).
- Not verified: whether the cloud refuses the state read of a doorbell that belongs to another account.
