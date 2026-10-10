# Design: passwords for the Solarpunk node (phase 1 of enhancement-secure-auth-system)

## Why now
Login and register are name-only: `POST /auth/login {"name": "alice"}` returns
Alice's session. Every other control in the app (sanctuary, care outreach,
panic, messages) assumes the session belongs to the person.

## Threat model
| # | Threat | Control |
|---|--------|---------|
| T1 | Impersonation by knowing a name | A password is required to log in. `register` never logs into an existing account (409). |
| T2 | Online guessing | Per-account attempt reservation (atomic, like the PIN): 5 failures -> lock; consecutive locks escalate 1m, 2m, 4m ... capped at 1h. Lock always expires (an attacker who knows a name can only delay the owner, never lock them out for good). Correct password resets. |
| T3 | Offline cracking of a stolen DB | bcrypt (cost 12) with per-hash salt. Min length 10; reject the 100 most common passwords. |
| T4 | Account enumeration through login | Same 401 message for unknown name and wrong password; a dummy bcrypt check runs for unknown names so timing matches. (Register reveals that a name is taken; unavoidable with unique names.) |
| T5 | Session theft | Sessions already expire. Changing a password revokes every other session. Full password login resets the PIN lockout (wires AuthService.reset_pin_lockout). |
| T6 | Claiming a legacy passwordless account | Accounts created before this change have no password. They can NOT be claimed through login. A legacy account sets its password only from a session it already holds (`POST /auth/set-password` with no current password). Until then, login for it is refused with a message explaining this. |
| T7 | Password in logs/errors | Passwords never logged; request models exclude them from repr. |

## Out of scope for phase 1 (tracked in proposal.md)
2FA (TOTP / WebAuthn), handles `@user@node`, recovery via trusted contacts.
