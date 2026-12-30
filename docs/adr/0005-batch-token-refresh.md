# Data refresh is batch-based and token renewal is prompted only when stale

The `aat` access token expires after 91 minutes and cannot be refreshed
([0001](0001-manual-token-paste-auth.md)). E-REDES publishes consumption with a
~24h delay. Hourly polling of a credential that is guaranteed to die is
therefore pointless.

## Decision

- The coordinator has no update interval. Data is fetched on setup, restart, and
  token renewal only.
- The last successful fetch is stored locally (without the token) and restored
  on restart. Sensors keep showing the last fetched values; `last_reset` comes
  from the date of the data, not from today's date, and the `data_date`
  attribute exposes which day the values cover.
- Startup checks the JWT `exp` locally. If the token is expired, E-REDES is not
  called and setup still completes with the stored values; historical import is
  not started until a usable token is present.
- A reauth prompt is started only when both are true:
  - the token is locally expired or E-REDES rejected it; and
  - the newest stored reading is more than 7 days old (or no reading has ever
    been imported).
- The condition is checked at setup and once a day, locally, without calling
  E-REDES. A token rejected by E-REDES while the stored data is still fresh
  keeps the entry serving that data instead of opening a reauth flow.

## Consequences

- A user who wants fresh data logs in and pastes a token only when needed;
  each renewal reloads the entry and the historical import resumes from the
  last imported hour.
- There are no periodic failing requests after the token expires.
- The reauth prompt explains that data is stale, links to the E-REDES login,
  and notes the 91-minute token limit.
- Automatic token renewal remains impossible without solving the login
  reCAPTCHA; the prompt cannot be eliminated, only moved to when it matters.
