# ADR-0079: DubFlow asks YouTube slowly and stops when it is refused

- Status: accepted
- Date: 2026-12-28
- Issue: #1327

## Context

On 2026-12-23 YouTube answered this owner's connection with its robot check after three jobs had searched and fetched at
the same time; it was closed for days. DubFlow made it worse in two ways: links were asked one right after the other, and
because the check's text mentions signing in and cookies it was shown as a video that needs an account.

## Decision

1. Requests to YouTube take turns, 20 seconds apart, across every DubFlow process (`download/pace.py`, state in
   `<install>/control/youtube-pace.json`).
2. A refusal (HTTP 429 or the robot check) is `RATE_LIMITED`. No request goes to YouTube for 30 minutes, then 2, 6 and
   24 hours after further refusals in a row; an answer ends the count. Links asked meanwhile fail at once and say so.
3. DubFlow does not work around the check: no other client, account, cookie or proxy is tried for it.

## Consequences

Many YouTube links take longer to be read. Other sites are not affected. Media bytes are not paced, only the requests
that read a page.
