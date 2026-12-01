# Changelog

All notable changes **this fork** makes relative to its upstream base,
[Taxuspt/garmin_mcp](https://github.com/Taxuspt/garmin_mcp). See `FORK.md` for the
invariants behind these and the upstream-sync procedure. The authoritative diff is
`git diff upstream/main...main` once the upstream remote is wired.

## Sleep summaries give each score part's target — 2026-12-01

The field-coverage run through Railway (2026-11-30) listed the sleep score's
targets as left out of `get_sleep_summary` and `get_sleep_summary_range`. Sleep
need, the recommended bedtime and the optimal sleep window it also listed are
already there, converted from Garmin's minutes to times of day, which the
check cannot match by value.

- Each stage now has the night's share (`deep_sleep_percent`,
  `light_sleep_percent`, `rem_sleep_percent`) beside its target as a share
  (`*_target_range_percent`) and as time (`*_target_range_seconds`).
- Total sleep time's target is `duration_target_range_seconds`; stress,
  awakenings and restlessness get `*_target_range`, Garmin's own levels.
- Test with the live block's shape and made-up numbers; it fails on the
  previous code.

## update_workout, from upstream #476 — 2026-12-01

`update_workout` replaces a saved workout's definition and keeps its id, so
calendar entries that point at it pick up the change; before it, a workout
had to be deleted and uploaded again. Taken from upstream's open PR #476 with
its tests. Aligned to the fork: it goes through the fork's step normaliser, so
pace text such as "10:30/mi" works as in `upload_workout`, and its description
says so; it is in the `workouts` tool profile; it reports `idempotentHint`
(replacing a workout with the same definition leaves the same state); the
remote server offers it, as it offers `delete_workout`, since a workout is
recreatable. Tool counts: stdio 184, remote 181.

## Upstream PRs taken before upstream merged them: #512, #516, #517, #487, #519 — 2026-12-01

Upstream's `main` has not moved since 2026-10-20; these are from its open PRs,
each cherry-picked with its tests (`-x` records the source commit), and listed
in FORK.md's "Upstream PRs taken before upstream merged them".

- **#517** `get_training_load_trend` no longer shows a day the watch did not
  recompute as a new day carrying the previous day's numbers.
- **#516** The run builders leave out a 0-minute warm-up or cool-down step.
- **#487** `get_vo2max_trend` picks the running or cycling series by sport, so
  a runner who also rides sees the running series.
- **#519** `get_power_duration_curve` keeps running subtypes such as
  `virtual_run`.
- **#512** Read tools and the upstream writes that leave the same state when
  repeated report `idempotentHint` true; the fork's `save_custom_health_report`
  joins them through `_FORK_IDEMPOTENT_TOOLS`.

Not taken: #518 (W/kg by the ride's local date; the fork already reads the
local date from the FIT file's own offset and takes the latest weigh-in by
time), #495 and #522 (recovery: the fork reads `recoveryTime` alone, and #495
would still let the phrase override it), #520 (garminconnect 0.3.21 and the
remote restore changes cover it), #490 (the fork has its own ECG tools), and
#492's remaining commits (the fork already labels the sensor times).

## Rate limits key on X-Real-IP: Railway does not vouch for X-Forwarded-For — 2026-12-01

The security review left one question open: whether Railway's edge appends
the connecting address to `X-Forwarded-For`, whose last entry the rate limiters
keyed on. It does not. Eleven `/register` requests from one machine, each with
a different made-up `X-Forwarded-For`, all got past a limit of ten an hour
(Railway's own request log recorded the one real address for all eleven). So
every limiter (sign-in, two-factor, token import, registration, authorization)
could be bypassed by changing that header per request.

- `_client_ip` keys on `X-Real-IP`, the edge's address for the connection,
  then the last `X-Forwarded-For` entry, then the peer. Verified on Railway
  after the deploy: eleven requests faking both headers got ten `400`s and a
  `429`, and the server logged the limit against the real address, so Railway
  replaces a client's `X-Real-IP`.
- OPERATIONS.md gains the eleven-request test, now also faking `X-Real-IP`; it
  must end in a `429`. Run against the deployed server after this change.
- Tests: the limiter stops the eleventh request whatever `X-Forwarded-For`
  says; both fail on the previous rule.

## Tool signatures are upstream's: no unused ctx — 2026-12-01

157 tools took `ctx: Context` only to call `get_client(ctx)`, and
`get_client` ignores it: the caller comes from the request's contextvar. The
parameter changed upstream's signature line on every upstream tool, which made
the commonest merge conflict (FORK.md's "recurring conflict": upstream inserts
a tool before one whose signature differs here). They now take no `ctx` and
call `get_client()`, with no change in behaviour.

- 154 of upstream's 158 tools now have upstream's exact signature header; the
  other four take parameters this fork adds. The four analytics report tools
  keep `ctx`, which they use for the caller's user id.
- Bodies keep `get_client()` rather than upstream's `garmin_client`: through
  the module proxy every remote call would gain the stdio server's call
  timeout and its "Re-run 'garmin-mcp-auth'" hints.
- The `Context` import goes from the 17 modules that no longer use it.
- `tests/unit/test_tool_signatures.py` fails on a tool whose `ctx` does nothing
  but find its client. Full suite green, the two-user remote test included.
## Sign-in findings from the security review — 2026-12-01

The security reviewer's findings in the remote sign-in code, each with a test
that forces the race or input at the step it happens (all fail on the
previous code):

- **One sign-in could mint two codes.** `_complete_auth_flow` read the pending
  sign-in, minted a code and then deleted the pending row without checking the
  delete, so two submits of the same form each got a code. It now claims the
  pending row first, by the DELETE's rowcount, and mints only if it won.
- **Two first sign-ins for one email** at once failed the second on the unique
  email (an IntegrityError, a 500). `_get_or_create_user` inserts with
  `INSERT OR IGNORE` and reads the row back.
- **`/import-token` with a JSON body that is not an object** (an array, a string)
  raised an AttributeError, a 500, once the secret matched. It answers 400.
- **The sign-in page** told users to import a token "if sign-in fails with a
  rate-limit error", an error it never shows: a rate-limited sign-in answers the
  same generic error as a wrong password, so the response cannot reveal which
  emails are allowed. It now says to import a token if sign-in keeps failing.
- **Local server:** the background login checked whether a runtime login had
  taken over and stored its own client in two steps, so a `login_to_garmin`
  landing between them was overwritten. Both are now under one lock.
- **The weekly security scan** had not run on its schedule since 2026-10-12,
  with the workflow reading as active. It was disabled and re-enabled to reset
  the schedule, and run by hand.

Not changed: a user taken off the allowlist cannot revoke their own tokens, but
every token use already refuses them, so a revocation would change nothing.
Still to verify: that Railway's proxy appends the real client address to
`X-Forwarded-For`, which the rate limiters key on.

## Smaller fixes, build pins, deployment tests and documents — 2026-12-01

From the full-code review.

- **Courses.** `download_course_gpx` on the remote server returns the GPX
  inline with the same cap as an inline activity download, and says so past
  it, rather than sending a reply the client refuses. The delete preview keeps
  an explicit zero distance and reads the activity from either payload shape.
- **Sweat loss** in US fluid ounces is added for a US account only; a UK
  account's imperial ounce is 4% larger.
- **Distance check.** When the recorded distance is not compared with the GPS
  track, the note says which condition stopped it (too few fixes, a track
  under 200 m, or no recorded distance), and the descriptions name the key the
  output carries (`gps_track_distance_meters`).
- **Workouts.** Pace text on a target given by id alone (6, without the key)
  becomes m/s like a `pace.zone` one; a repeat count sent as text becomes a
  number. The unschedule tools warn that a Garmin Coach entry may not be
  restorable with `schedule_workout`; they take no confirm step, which would
  change upstream's tool contract.
- **Logs.** urllib3's "Connection pool is full" warning no longer reaches the
  remote server's stderr, where Railway shows it as an error; other urllib3
  warnings still do.
- **Build and CI.** Both images take uv as 0.11.32 by digest, not `latest`; the
  remote image installs dependencies before copying the source, so a source
  change no longer reinstalls them. The entrypoint also takes ownership of
  `/data` when only `/data/garmin_sessions` is root-owned. PR Validation's
  `test-installation` checks the package imports and the entry points exist
  (it could not fail before), and the PR title and branch reach its `pr-info`
  script through the environment, not as shell text.
- **Deployment rules tested.** `tests/unit/test_deployment_config.py` pins the
  port order, no `VOLUME`, the `railway.json` builder, the `/data` paths, the uv
  pin and the entrypoint's ownership check.
- **Documents.** FORK.md gives the port order as the code has it and lists the
  health-status tools; the menstrual tool says 90 days; the Dependabot note
  gives the `mcp` floor; a comment on the Garmin Coach baseline pace keeps its
  technical conclusion without the account's personal details.

## Times at the edges: a clock-change night, UTC+0, a refused settings read — 2026-12-01

- **Sleep on the night the clocks go back** carried one `utcOffsetHours` for the
  whole night, so its epochs after 2 AM read an hour late. `get_sleep_data` now
  adds `utcOffsetHoursAfterChange`, `clockChangeGmt`/`clockChangeLocal` and
  `localTimeZone`, and places Garmin's time text by the profile zone at each
  time, as the day series already do.
- **SpO2 on a UTC+0 day** treated the day's zero offset as missing and placed
  the hourly rows in the profile zone (five hours off in New York's winter).
  Zero is now the day's own offset.
- **Step buckets without a profile zone** kept Garmin's GMT text with no `Z`
  when the settings read failed; the `Z` is now added either way.
- **Blood pressure** passed Garmin's `measurementTimestampGMT`/`Local` text
  through with no zone; GMT now ends in `Z` and local carries its offset.
- **A weigh-in's reply** gave its local time with no offset, and no GMT time
  when only the local one was passed. garminconnect places that local time in
  the profile zone and derives GMT from it; the reply now says the same.
- **A refused settings read** (a 429) left local times unlabelled and "today"
  on the server's UTC date. `profile_time_zone` now keeps the zone last read
  for each Garmin account. Only a server that has never read the account's
  zone falls back to UTC.
- **The contract checks values.** `tests/units_times_contract.py` now fails a
  `*_gmt` value without `Z` and a `*_local` value without an offset; the
  sweep's blood-pressure stand-in carries a reading, so the check reaches it.
- Tests: `tests/integration/test_time_edge_cases.py`; eleven checks fail on the
  previous code.

## Remote session restore: says why, backs off, writes off the event loop — 2026-12-01

- **Every failed restore said "session expired ... re-authenticate".** A
  restore is a token login plus profile and settings requests, and it fails for
  reasons that have nothing to do with the tokens: Garmin rate-limiting
  Railway's IP, or an outage. Signing in again then only sent another login
  into the limit. `SessionManager.get_client` now raises `SessionUnavailable`
  with a message by cause: rate-limited and unreachable keep the session and
  say to try again; a rejection says to re-authenticate. None now means only
  that no session is saved ("No Garmin session is saved for your account").
- **Every call retried the restore.** Nothing remembered a failure, so while
  Garmin refused the server, each tool call (and each claude.ai retry) made a
  fresh token login. A failure is now answered from memory for a backoff
  (120 s after a 429, 60 s after a rejection, 30 s otherwise), per user;
  saving or removing the session ends it.
- **Session writes ran on the event loop.** The import endpoint, the sign-in
  page's import and both garth sign-in paths wrote the session synchronously,
  and the write waits for the user's lock, which a restore holds across live
  Garmin requests; an import during a slow restore stalled every request. They
  now run through `asyncio.to_thread`.
- Tests: the cause per error (including a 429 wrapped in an authentication
  error), no Garmin request within the backoff, a new session ending it,
  per-user backoff, the resolver passing the reason through, and the import
  write off the event loop; they fail on the previous code.

## garminconnect 0.3.21 — 2026-12-01

The pin moves from 0.3.20 to 0.3.21, its own PR as FORK.md requires.

- **What 0.3.21 changes for this fork.** Logging in from saved tokens loads
  the profile, and 0.3.20 raised `GarminConnectAuthenticationError` for any
  failure of that load: an outage, a server error or a 429 read as rejected
  tokens. 0.3.21 raises an authentication error only for a 401/403, a
  `GarminConnectTooManyRequestsError` for a 429, and a
  `GarminConnectConnectionError` for anything else that persists. The stdio
  startup and `garmin-mcp-auth` already handle all three; the remote server's
  session restore uses the distinction in the next change.
- **Also in 0.3.21, not used here:** dog profiles, activity photos and a
  sleep-window editor (new methods; no tools are built on them).
- **Unchanged:** the token client (`garminconnect/client/`) is identical, so
  the stored-token format, token import and session restore are untouched.
- `tests/integration/test_garminconnect_client.py` passes on 0.3.21 (22 tests),
  with three added that pin the profile-load error per status (503, 429, 401);
  the 503 and 429 cases fail on 0.3.20. Full suite green.

## Analytics: the morning Training Readiness; a rate limit stops the fetch — 2026-12-01

- **Training Readiness was the post-workout score on workout days.** Garmin
  keeps a snapshot at wake-up and one after each activity, newest first, and
  `_normalize_day` took the first. On the captured 2026-10-27 day that is 20
  (after a run) instead of the morning's 79, so baselines mixed morning and
  post-workout scores and a run day read as a readiness anomaly. It now takes
  the `AFTER_WAKEUP_RESET` snapshot, else the earliest; the metric is labelled
  "Training readiness (morning)". No extra Garmin request: the same call.
- **A rate limit shrank the window silently.** Every failed call read as a day
  without data, a 429 included, so once Garmin began refusing, the rest of the
  window dropped out and baselines and anomalies were computed on the days
  fetched before it, with only `sample_days` to show it. A 429 now stops the
  fetch at once (no further request) and the tool answers: "Garmin is limiting
  requests (HTTP 429) after N of M days (start to end). Nothing was computed".
  Other failures still read as a day without that metric.
- Tests: the live two-snapshot day, the no-context fallback, and a 429 on a
  day and on the activity list, each failing on the old code.

## Browser sign-in returns to claude.ai — 2026-12-01

The CSP on the remote server's pages carried `form-action 'self'`. Browsers
apply `form-action` to the redirect that follows a form submission, and the
sign-in and token-import forms end in a 302 to the OAuth client's redirect URI
(claude.ai, or loopback for Claude Code). Chromium 158 submitted the form and
then refused the redirect, so no browser sign-in could reach its client. The
header had been served that way since the security headers were added; existing
connections kept working because claude.ai renews its tokens without a sign-in,
and Railway's logs (from 2026-11-08) show no browser sign-in since.

- `remote.security_headers()` builds `form-action` from `'self'`, loopback on any
  port, and each host in `GARMIN_ALLOWED_REDIRECT_HOSTS` (default claude.ai and
  claude.com), the hosts `redirect_uri_allowed` already accepts. A configured
  value that is not a host name stays out of the header. `[::1]` is not listed:
  CSP host sources cannot name an IPv6 literal.
- `tests/integration/test_signin_redirect_browser.py` boots the real remote
  server and signs in through Chromium by token import, to claude.ai and to
  loopback, then exchanges the code at `/token`; a `'self'`-only control must be
  blocked. Verified failing on the old policy. No request leaves the machine:
  claude.ai resolves nowhere in the test browser.
- `playwright` joins the dev dependencies; CI and PR Validation install Chromium
  before the suite, and the test fails in CI, rather than skips, without it.

## Sign-in and OAuth hardening from a security review; ECG lists page themselves — 2026-11-19

A full-file security review of the remote sign-in and OAuth code found eight
issues, all in code older than the review; this fixes all eight.

- **Sign-ins return only to approved hosts.** Client registration was open to
  any redirect address and the sign-in page did not say who was asking, so a
  link to the genuine sign-in page could hand the account to a stranger's app.
  Registration now refuses, and stored clients are filtered to, loopback and
  https on `GARMIN_ALLOWED_REDIRECT_HOSTS` (default `claude.ai,claude.com`).
  The sign-in page names the app and the host it returns to.
- **The allowlist holds at every token use**, not only at sign-in: an email
  taken off `GARMIN_ALLOWED_EMAILS` loses its connections at their next
  request. Tokens are refused, not deleted.
- **The login handler refuses a dead sign-in before calling Garmin.** It used
  to try any email and password against Garmin first, which told a right
  password from a wrong one and counted each try against the account.
- **Unauthenticated storage growth is bounded:** `/register` and `/authorize`
  are rate-limited per IP, expired codes and tokens are purged, and stored
  clients are capped at 200, dropping the oldest unused.
- **Token-import refusals on the sign-in page come before the allowlist
  check**, so they no longer reveal which emails are on it; a non-ASCII import
  secret is refused instead of raising a server error.
- **Authorization codes and refresh tokens are strictly single use**: of two
  concurrent exchanges only one succeeds.
- **Saved reports fail closed** on the remote server when the caller cannot be
  identified, rather than falling back to one shared file.
- **`get_ecg_recordings` pages back through the range itself.** Garmin answers
  with the newest 20; the tool asks again ending on the oldest one's day until
  a reply comes back short, so a 21-recording history comes back whole (checked
  against a live account with 21). `may_have_more` now appears only when paging
  cannot reach the start of the range.

## Remote logs are labelled by severity on Railway — 2026-11-19

- **The remote server sends INFO and below to stdout and WARNING and above to
  stderr.** Everything went to stderr before, Python logging's and uvicorn's
  default, and Railway labels every stderr line an error, so each startup line
  and each request line showed as an error. The startup banner moves to stdout;
  the configuration error and the missing-allowlist warning stay on stderr.
  uvicorn runs without its own log config, so its lines follow the same split.
  The stdio server is unchanged: its stdout carries the MCP protocol.

## Weekly tools say which week they mean; the remote server can withhold tools — 2026-11-19

- **`get_weekly_steps` and `get_weekly_stress` give `week_end`** and say that
  Garmin's weeks there are 7-day spans counted back from `end_date` (for
  Thursday 2026-11-19 the latest runs Friday 2026-11-13 to Thursday
  2026-11-19), checked against a live account.
- **`get_weekly_intensity_minutes` gives `week_end` and marks the unfinished
  week** (`partial`, `days_counted`): its weeks are calendar weeks, the ones
  Garmin counts the weekly goal over (Monday to Sunday on the live account
  checked), so the current week's total is not read against a full week's
  goal.
- **The remote server reads `GARMIN_DISABLED_TOOLS`**, the variable the stdio
  server already reads: the tools it names are not offered, so their
  descriptions cost no context (the women's health tools on an account they
  do not apply to, say). A name that matches no tool is logged, not fatal, so
  a typo cannot stop a deploy; `REMOTE_EXCLUDED_TOOLS` still fails closed.

## Pull requests merge themselves on green checks — 2026-11-19

- **CLAUDE.md:** every PR a session opens gets auto-merge turned on, so it lands
  once the four required checks pass; the owner reviews after the merge.
- **OPERATIONS.md** records the two repository settings this rests on: "Allow
  auto-merge" and "Automatically delete head branches", both on.

## Analytics: today is unfinished; weeks follow Garmin's first day — 2026-11-19

- **Today's still-accumulating metrics wait until the day is over.** Steps,
  active calories, average stress, activity duration, recovery pressure and
  resting heart rate (which Garmin revises through the day) were counted for
  today as if the day were complete: at 8 AM, 900 steps against a typical
  9,000 was flagged as an anomaly every morning, and pulled the 7-day steps
  average down by about 1,160. They are now left out of baselines,
  anomalies, correlations, averages and custom reports until the date rolls
  over in the profile's time zone. Overnight metrics (sleep score and
  duration, overnight HRV, Training Readiness, Body Battery high) are final
  once the athlete wakes and count for today. `get_health_baselines` judges
  an accumulating metric on its last full day (`latest_date`) and shows
  today's value as `today_so_far`; the tools say so in `today_partial`.
- **The weekly review gives three views of the week.** Beside the rolling 7
  days against the 7 before (`comparisons`, now dated in `rolling_7_days`),
  `garmin_week` gives this week so far against the same days of the week
  before (like for like: a Wednesday is never three days against seven) and
  the last full week against the one before it, by the profile's first day
  of the week.
- **Weeks follow Garmin Connect's "First Day of the Week"** (Monday,
  Saturday or Sunday, from the profile's `firstDayOfWeek`; Monday when it
  cannot be read). `run_custom_health_report` groups weeks by it and labels
  each by its first date (`2026-11-16`) instead of an ISO week
  (`2026-W47`); the Garmin Coach request sends it in place of a fixed
  `monday`.

## Review of the rest of the code: twenty-two fixes — 2026-11-19

A review of every source file the sign-in review did not cover found
twenty-three problems. Twenty-two are fixed here, each with a test that fails
without the fix; one is left for a decision (below).

**Numbers that came out wrong**

- **Analytics count rest days.** A day with no activity was left empty rather
  than zero, so activity averages ran over active days only: one 2 h run in a
  week read as a 2 h daily average. When the activity list is fetched, rest
  days are zero; a failed fetch still leaves them unknown, and a day with
  nothing but zero activity is not counted as a day with data.
- **`get_health_baselines` judges the latest day against the days before it.**
  The day was inside its own baseline, which pulled the mean toward it and
  shrank its z-score (4.9 for a spike that is 18.7 against the days before).
- **Analytics windows are calendar days.** Days with no data were dropped and
  the rest indexed as if consecutive, so a lag of one day across a missing day
  paired days two apart, and the weekly review's "last 7 days" spanned 8.
  Lags, baselines, anomalies and the weekly review now go by date.
- **Lap power without a native average is weighted by time**, as every other
  record analytic is: with smart recording, densely sampled stretches counted
  for more than their time (250 W for a lap that averaged 180 W).
- **Two weigh-ins on one day use the later one** for W/kg, not the heavier.
- **A zero UTC offset is the record's own.** `timedelta(0)` is falsy, so a
  record at UTC+0 (London in winter) took its parent's offset or the profile
  zone instead, and a local time could disagree with its own GMT partner.
- **A stress reading of 0 counts**, at the bottom of the rest band; only -1
  and -2 are gaps.
- **Coach goal times read as race clocks**: 2:05:00, not "125:00".

**Times on the wrong day or in the wrong zone**

- **`get_running_economy` defaults to the profile zone's today**, not the
  server's UTC date.
- **`create_manual_activity` reads `start_time` in the profile's zone** when no
  zone is given, not UTC: "7 AM yoga" in New York was logged at 2 AM.
- **The recovery estimate from recent activity is dated on the athlete's day**,
  with `as_of_local` and `local_time_zone`; it was dated by the server's UTC
  date, tomorrow every evening in the Americas.
- **ECG upload and processing times** take the offset of the recording's own
  start time when it has no `timeZoneOffsetInSeconds`, as `start_time` does,
  and name `local_time_zone` when the profile zone is used.
- **A failed profile-settings read is tried again**, not cached as empty for
  the client's life, which left every tool without the profile's zone.

**Writes and requests Garmin rejects or corrupts**

- **`update_custom_food` keeps every nutrient Garmin stores**, including those
  it takes no parameter for (vitamins A and C, added sugars, mono- and
  polyunsaturated fat), and the record's type, region and language; the
  full-replace PUT erased them.
- **A repeat group with no `endCondition` gets an "iterations" one** before
  upload; Garmin otherwise corrupts the repeat count.
- **Menstrual calendar windows are 90 days**: garminconnect documents that
  Garmin rejects 92, the size used.
- **A runtime `login_to_garmin` reaches every tool.** On the stdio server it
  replaced only the resolver's client, so tools that use their module's client
  kept failing until a restart, or kept using the previous account. The new
  client now goes where every module looks, a background login finishing late
  cannot undo it, and the old account's cached profile settings are dropped.

**Replies too big, partial or misleading**

- **`get_activity_fit_data(include_records=true)` leaves out records that would
  take the reply past 1,000,000 characters** (what MCP clients accept) and says
  how to page through them with `get_activity_fit_messages`.
- **Remote inline downloads are capped so their base64 fits one reply**
  (about 747 KB of file, from 8 MiB).
- **`get_ecg_recordings` flags a full page** (`may_have_more`): Garmin returns
  at most 20 per call, and the next page's token is not known from a live
  reply, so it is flagged rather than followed.
- **`get_activities_by_date` refuses a negative page**, as `get_activities` does.
- **The delete preview keeps a distance or duration of 0.**

**Left for a decision:** with no `end_date`, the analytics include today's
unfinished day as if complete, so at 8 AM a 900-step morning can read as an
anomaly against full days. The fix (end on yesterday by default, or mark today
partial) changes what the tools mean by "today", so it is not made here.

An existing test pinned the old goal-time text ("105:00" for 6,300 seconds)
and now expects "1:45:00".

## Review of the remote server and sign-in code: eight fixes — 2026-11-19

A review of the remote-server and sign-in files found eight problems; each is
fixed here, with a test that fails without the fix.

- **One user per Garmin email, merged at startup.** The case-insensitive user
  lookup (2026-11-02) did not merge users that already existed in two cases,
  so an import could land on a user the claude.ai connection does not use. At
  startup the server now merges them: the oldest is kept, the others'
  authorization codes and access and refresh tokens move to it, the newer of
  their Garmin sessions on disk is kept under it, and their saved reports are
  combined (the kept user's definition wins a name clash). Every stored email
  is normalized, so lookups are an exact match.
- **Emails fold case as the allowlist does.** The lookup compared SQLite's
  `lower()`, which folds ASCII only, against Python's `str.lower()`; an email
  with a non-ASCII capital made a second user. Emails are now folded in Python
  only.
- **One user's session restore no longer blocks every other user.**
  `SessionManager.get_client` held one lock across the live Garmin login of a
  restore. Restores, session writes and removals now take a lock per user;
  the shared lock guards only the cache.
- **A replaced session stays replaced.** garminconnect saves a token refresh to
  the directory the client loaded from, so a client still in use after an
  import could write the old tokens back over the imported ones. Replacing or
  removing a session now stops the old client saving refreshes.
- **`login_to_garmin` refuses a symlinked token path before logging in.**
  garminconnect refuses to save tokens through a symlink, so the tokens from a
  correct one-time code were lost, and the message cut off the path. The tool
  now checks first and names the real directory.
- **The optional base64 token copy is never written through a symlink.** It
  is opened without following links, and an existing file is restricted to
  owner-only before tokens are written.
- **`inspect_garmin` returns valid JSON however much `find` or `fields`
  match.** Oversized matches were cut mid-JSON; now an oversized value is
  replaced by its size and matches beyond the cap are counted, and a result
  that still cannot fit lists each call by size. The 300-match limit now also
  holds within a single object.
- **A non-ASCII `X-Import-Secret` is refused with 401**, not a 500: the
  secret is compared as bytes.

## History out of the documents; the history check widened — 2026-11-19

- **`FORK.md` says only what is true now.** Its "History" section, a second and
  incomplete record of the upstream syncs (it left out the 2026-06-18, 06-19
  and 06-20 syncs), is replaced by a pointer here. Its invariants, decision log
  and sync procedure lose the dated stories this file already holds: the
  training-plan tools' removal, the 2026-10-27 sync's worker threads, the
  path-guard's origin, the time-text change, the email-only import, the
  2026-09-10 `nutrition.py` hunk and the 2026-10-14 helper drift. Dates that
  are evidence for a claim (a measured plan week, a verified unit, a live
  snapshot) stay beside the claim. The suite's test count ("1683 at time of
  writing", against 2,076 with this change) is dropped: nothing kept it current.
- **`OPERATIONS.md`** describes the account-level Actions halt by its symptoms
  and its check, without the 2026-10-14..10-27 outage it was learned from, and
  drops "now" and "beforehand" from the Dependabot and CodeQL notes.
- **`tests/unit/test_no_history_in_docs.py`** (new) fails on a phrase about the
  past, "at time of writing", or a date tied to a change in `README.md`,
  `FORK.md`, `OPERATIONS.md`, `SECURITY.md`, `CLAUDE.md`,
  `.github/WORKFLOWS.md` or `docs/`. Evidence dates are not flagged; a
  present-tense line that matches is listed in `ALLOWED` with its reason.
- **`test_no_history_in_code.py` catches more of upstream's history**: "used to
  default/go/swap", "the earlier", "this produced", "now has", a "Regression:"
  label and "Bug N". The 14 upstream lines this newly matches are listed in
  `UPSTREAM_TEXT`, word for word; none of the fork's own lines match. The list
  says some entries come from upstream PRs taken before upstream merged them.
  String literals (test data, error text) stay outside the check: dated error
  messages such as "No data found for 2024-01-15" would read as history.
- **`CLAUDE.md`** extends the present-tense rule to the reference documents.
- **`.claude/skills/babysit-prs/project.md`** drops the two open decisions
  already settled, the garminconnect upgrade (0.3.20 is pinned) and the Python
  3.12 minimum (`requires-python = ">=3.12"`), and its version constraints read
  as `pyproject.toml` does (`garminconnect==0.3.20`, `mcp>=1.30.0,<2`). Its
  rules are unchanged.
- Two entries this file was missing are added below: the Desktop extension's
  source (2026-11-02) and oauthlib 4.0.1 (2026-11-06).

## Running economy: Garmin's coaching phrase — 2026-11-10

- **`get_running_economy` gives `feedback`:** Garmin Connect's coaching phrase
  for the classification, the text the website shows under the score. Garmin's
  reply carries only the classification; the website takes the phrase from its
  own translations (`reportswidget.properties`, `re_feedback_<CLASS>`), from
  which the seven phrases are copied word for word. A classification without a
  phrase gets none, and the band still comes from the score.
- **The no-score message gives Garmin's conditions:** running VO2 max and
  lactate threshold estimates already in place, 5–7 outdoor runs of 30 minutes
  or more with the Run or Track Run profile and GPS, an accessory that measures
  step speed loss, steady easy-to-moderate runs on fairly flat ground, and a
  current height and weight. The history tool's no-score message says the same.

## Running economy bands — 2026-11-10

- **`get_running_economy` gives the score's band and the next one up**, from the
  table in Garmin Connect's Running Economy help: Elite 184 and below,
  Superior 185–189, Expert 190–194, Well-Trained 195–204, Trained 205–214,
  Intermediate 215–224, Recreational 225 and above. `band` has the name and its
  low/high scores; `next_band` has the better band's name, the score it starts
  at (`at_or_below`) and `points_to_go`. Lower is better. The band is worked out
  from the score, so it does not depend on how Garmin spells its
  classification.
- **The docstring says the score has no unit**, as Garmin Connect shows it, and
  that Garmin describes running economy as oxygen per kilogram per kilometre.
- **`get_running_economy_history` says its weekly periods are seven-day spans
  from `start_date`**, not calendar weeks: Garmin counts them from the requested
  start, so a range starting on a Monday gives Monday-to-Sunday weeks.

## Two fields the coverage report showed missing — 2026-11-10

From a `scripts/field_coverage.py` run against a live account after the day's
upstream PRs:

- **`get_activity` and its laps give `step_speed_loss_mps`** beside
  `step_speed_loss_percent`: the speed lost on each step's ground contact, in
  m/s as Garmin sends it, the input Garmin's running economy rests on.
- **`get_nutrition_summary_between_dates` gives the remaining daily goals**
  Garmin sends: `added_sugars_goal`, `saturated_fat_goal`, `calcium_goal`,
  `iron_goal`, `vitamin_a_goal`, `vitamin_d_goal`, beside the totals it already
  returned for those nutrients.

## Sensor summary times name their zone — 2026-11-10

- **`get_activity_fit_messages(output_format="device_summary")`** gives each
  sensor's first and last sighting as `first_seen_gmt`/`first_seen_local` and
  `last_seen_gmt`/`last_seen_local`, in place of upstream's bare `first_seen`
  and `last_seen`. device_info timestamps are UTC; the local time is at the
  watch's own offset from the activity message, and is left out when the file
  has none.
- New `tests/integration/test_fit_device_summary_times.py` runs the summary
  through the units-and-times contract check, which no test did before.

## FIT field names and sensor health (upstream #492) — 2026-11-10

Cherry-picked from Taxuspt/garmin_mcp#492 while still open there: its eight
commits after #488's two, under their upstream author.

- **Undocumented Garmin FIT fields get names** in `get_activity_fit_messages`,
  each with a confidence tag. Confirmed ones are renamed: record
  `unknown_144` is `strap_heart_rate`, `unknown_143` `body_battery`; session
  205/215/216 `begin_potential_stamina` and `begin_`/`end_body_battery`;
  device_info 32 `battery_level`. Candidates (performance condition, stamina,
  wrist heart rate, the Firstbeat fields in message 140) are described but
  keep their `unknown_<n>` name.
- A renamed field keeps `raw_name`, and asking for it by its `unknown_<n>`
  name still works. The reply's `field_aliases` gives each mapping's
  confidence, evidence and the firmware it was checked on (fēnix 8 24.13 and
  24.14), and flags a file from other firmware.
- **`output_format="device_summary"`:** one row per sensor serial, source and
  type from device_info (product, firmware, battery status and level,
  connects and reconnects, presence at the end), plus heart_rate against
  strap_heart_rate coverage from the records.
- **`every_n`** keeps every nth record of a record stream.

## FIT messages small enough for claude.ai (upstream #488) — 2026-11-10

Cherry-picked from Taxuspt/garmin_mcp#488 while still open there, both commits
under their upstream author.

- **`get_activity_fit_messages` takes `fields`:** only the named fields (plus
  the timestamp) are returned; `unknown_NNN` names work.
- **`output_format`:** `"compact"` (`{name: value}`, no nulls, units listed
  once per message type) or `"columnar"` (one array per field per message
  type). `"verbose"` stays the default.
- **Every reply stays under 1,000,000 characters.** A page that would exceed it
  ends early with `pagination.truncated_by_size` and `next_offset`. A verbose
  record costs about 7 KB, so a large page used to close the claude.ai
  connection ("message from the server was too large").
- **Record field 108 is decoded** as `enhanced_respiration_rate` (breaths/min),
  from the current FIT SDK profile that fitparse 1.2.0 predates.
- A lap's `message_index` field stays out of the columnar position column.
- FIT `date_time` values still end in Z (UTC) in every format.

## Eleven open upstream PRs taken ahead of upstream — 2026-11-10

Cherry-picked from Taxuspt/garmin_mcp while still open there, each under its
upstream author. FORK.md ("Upstream PRs taken before upstream merged them")
says what to keep when upstream merges them.

- **FIT summary accuracy (#496, #497, #500, #501, #503):** heart-rate drift,
  grade-bucket averages, climb averages and temperature summaries are weighted
  by recorded time rather than by sample count, and a climb ends at the first
  flat sample.
- **Heart-rate summaries (#482):** null samples are ignored.
- **Course details (#483):** an explicit zero distance or elevation is kept,
  not replaced by the fallback field.
- **Activities (#484):** a negative pagination offset is refused.
- **Energy balance (#505):** the partial current day and future days are left
  out of both means and counted (`days_excluded_partial`,
  `days_excluded_future`). The current day is the athlete's, in the profile's
  time zone, as elsewhere in the fork.
- **Scheduling (#507):** `schedule_workout` and `schedule_workouts` return the
  calendar entry's `scheduled_workout_id` when Garmin's reply carries one, so a
  scheduled workout can be moved or removed without looking it up.
- **Nutrition goals (#511, adapted):** `get_nutrition_summary_between_dates`
  adds Garmin's activity-adjusted carbs, protein and fat targets
  (`adjusted_carbs_goal`, `adjusted_protein_goal`, `adjusted_fat_goal`) beside
  the goals it already returned. The fork keeps its flat `*_goal` fields rather
  than upstream's nested `goals` object.

## Running economy tools — 2026-11-10

- **`get_running_economy`:** Garmin's latest running economy score and
  classification (such as `INTERMEDIATE`) as of a date, today by default, with
  the date Garmin computed it.
- **`get_running_economy_history`:** each scored day, or week, over a range of up
  to a year (Garmin refuses longer). Unscored periods are counted
  (`periods_requested`, `periods_with_score`), not listed; with two or more
  scores, `change` is the latest minus the first.
- Both use garminconnect 0.3.20's `get_running_economy()` /
  `get_running_economy_range()`, are read-only, and are in the `training`
  profile. Keys Garmin adds to a reading pass through by name.
- The score is returned as Garmin sends it, with no account-unit companion:
  Garmin's manual describes running economy as oxygen per kilogram per
  kilometre, but does not say the score is in that unit.
- Garmin computes a score only after several outdoor runs with a strap that
  measures step speed loss, such as the HRM 600; before that, both tools say so.
- Tool counts: stdio 183, remote 180.

## Remote sign-in: day-long access tokens; metadata names the MCP endpoint — 2026-11-10

- **Access tokens issued to claude.ai last a day instead of an hour.** claude.ai
  renews its access token with the refresh token, and a renewal it misses leaves
  the connector refused until you sign in again. A day keeps renewals to about one
  a day. Refresh tokens still last 30 days and rotate on every use. Tokens issued
  before the change keep their one-hour expiry; the next renewal issues a day-long
  one.
- **The protected-resource metadata's `resource` is the MCP endpoint's URL,
  path included** (`https://<domain>/mcp`, not `https://<domain>`). RFC 9728 has a
  client discard metadata whose `resource` is not the URL it requested, and
  Anthropic's connector docs require the URL as entered in Claude. The document is
  now also served at the path-suffixed `/.well-known/oauth-protected-resource/mcp`,
  where a client without the 401's pointer looks first. The server does not bind
  tokens to `resource`, so signed-in connectors are unaffected.
- **New tests:** `tests/unit/test_token_lifetime.py`; the metadata at both
  locations in `test_oauth_discovery.py` and, through the real remote server, in
  `test_remote_end_to_end.py`.

## oauthlib 4.0.0 → 4.0.1 — 2026-11-06

Dependabot's lock-file bump (`uv.lock` only); oauthlib still arrives only
through garth → requests-oauthlib. No code change.

## Every tool in a tool profile; a check for history in code — 2026-11-02

- **`GARMIN_TOOL_PROFILE` now covers every tool but one.** 26 tools were in no
  profile, so setting any profile dropped them: the Garmin Coach plan tools,
  `reschedule_workout`, `push_workout_to_device`, the device and sensor tools,
  `get_gear_activities`, the eight analytics tools, `get_health_status` /
  `get_health_status_range`, `set_heart_rate_zones`, `inspect_garmin` and the
  two auth tools. Each is now in its area's profile:
  - `health`: Health Status and the analytics;
  - `workouts`: the Coach plan, rescheduling, sending to the watch;
  - `activities`: `get_gear_activities`;
  - `training`: `set_heart_rate_zones`;
  - a new **`devices`** profile: the device tools, `get_sensors`,
    `get_primary_training_device` and `push_workout_to_device`;
  - every profile: `check_garmin_auth` and `login_to_garmin`. Without them, a
    local server started with a profile could not sign in again once its
    tokens expired.
- **`inspect_garmin` stays out of every profile on purpose.** It serves every
  area, and is added with `GARMIN_ENABLED_TOOLS`. It is listed in
  `NO_PROFILE_TOOLS`.
- **New tests:**
  - every registered tool is in a profile or in `NO_PROFILE_TOOLS`;
  - every profile keeps the login tools;
  - the README profile table gives each profile's real size.
- **Profile sizes:** `minimal` 22, `health` 69, `activities` 45, `workouts` 33,
  `training` 42, `nutrition` 25, `devices` 15. The remote server ignores
  profiles, so nothing changes on Railway.
- **`tests/unit/test_no_history_in_code.py`** enforces the comment rule from
  CLAUDE.md. It fails on any of these in a comment or docstring under `src/`,
  `scripts/` and `tests/`:
  - a PR or issue number;
  - a month and year;
  - a date beside a verb of change;
  - a phrase about the code's past ("used to send", "previously", "no longer").

  A date alone is allowed, since tests name the day their data comes from. The
  46 upstream lines that match are listed word for word in `UPSTREAM_TEXT`, and
  a listed line that disappears fails the check too. The one fork line it
  caught, a test heading saying what the sensors tool "used to send", is
  reworded.
- **`tool_profiles.py`'s docstring** no longer gives a tool count; its "155" was
  upstream's figure.

## Saved reports kept on the data volume; one user per email — 2026-11-02

- **Saved analytics reports survive redeploys.** On the remote server, the
  per-user store defaulted to the container's home directory, which every
  redeploy replaces, so saved report definitions were lost. It now defaults to
  the directory above the Garmin sessions (`/data` on Railway).
  `GARMIN_REPORTS_PATH` still overrides it; the stdio server is unchanged.
- **One user per Garmin account, whatever the email's case.** Users were looked
  up by the email exactly as typed while the allowlist ignores case. So signing
  in as `Me@x.com` and importing as `me@x.com` made two users, and the import
  landed on the one the claude.ai connection does not use. The lookup now
  ignores case and surrounding spaces. Rows stored in another case are still
  found, and where case variants exist the oldest is the user. New users are
  stored in lowercase.
- **`docker-compose.remote.yml` passes `GARMIN_ALLOWED_EMAILS` and
  `GARMIN_IMPORT_SECRET` through.** As shipped, it set neither, so every login
  was rejected.

## README: remote-first, reference material moved to docs/ — 2026-11-02

The README is now this fork's own document: the remote server on Railway first,
the local stdio server as the fallback.

- **Moved out of the README:**
  - the high-level workout builders and the raw `upload_workout` end
    conditions and target types → `docs/workouts.md`, which also documents
    `create_run_workout` and `create_run_interval_workout`;
  - "Intentionally Skipped Endpoints" → `docs/skipped-endpoints.md`;
  - Garmin Connect China setup → `docs/garmin-cn.md`.
- **`.gitignore`** un-ignores `docs/*.md`; upstream ignores `docs/`.
- **Corrected against the code:**
  - profile sizes: `health` 57, `activities` 42, `training` 39; `health` leaves
    out `get_health_status` and `get_health_status_range`, and 26 tools are in
    no profile;
  - tool profiles and filters apply to `garmin-mcp` only; the remote server
    ignores them;
  - Data Management logs body composition, blood pressure and hydration; it has
    no export helpers;
  - the multi-account example installs this fork, not upstream;
  - `SESSION_STORAGE_PATH` holds garminconnect's `garmin_tokens.json`, not
    garth's files, and `GARMIN_IMPORT_SECRET` gates both import paths;
  - running `garmin-mcp-remote` locally needs `DB_PATH` and
    `SESSION_STORAGE_PATH` off `/data`; `docker-compose.remote.yml` needs
    `GARMIN_ALLOWED_EMAILS` added;
  - the `.dxt` rebuild is `uv run bash scripts/build_dxt.sh`;
  - `GARMIN_IS_CN` for Docker goes in `docker-compose.yml`'s `environment:`,
    not `.env` alone, and the remote server has no garmin.cn support.
- **Newly documented:** `MCP_SCOPE`, `LOG_LEVEL`, `GARMIN_REPORTS_PATH` (whose
  default is outside `/data` in the remote image) and `GARMIN_MCP_CALL_TIMEOUT`
  for the remote server; the `/import-token` curl call and its replies.
- **Placeholders** replace a personal local path, an example workout id and a
  watch model.

## Desktop extension runs this fork — 2026-11-02

- **`dxt/manifest.json` launches this fork's server** (`uvx --from
  git+https://github.com/tagsvc/garmin_mcp`) in place of upstream's, which it
  ran while listing this fork's tools; its repository and homepage point here,
  and the author credit stays. `garmin-mcp.dxt` is rebuilt. Checked: `uvx
  --from` this repository installs the fork's server on garminconnect 0.3.20.
- **README:** the one-click install downloads this repository's `.dxt`, not
  upstream's release, and an "About this fork" note says what the fork is and
  adds, linking `FORK.md`, `OPERATIONS.md` and `CHANGELOG.md`.

## Fastest splits — 2026-11-02

`get_fastest_splits`, on garminconnect 0.3.20's `get_fastest_splits()`, gives
Garmin's best 1K, mile and 5K efforts (and longer distances, where run) for a
date range, ranked by time for each distance. Each effort has:

- its time, in seconds and as m:ss;
- its average speed and pace in the account's units;
- the date and the `activity_id`.

The bests come from each activity's recorded distance, so a run with a wrong
distance gives a wrong best. The tool's description says so, and the tool runs
no distance check of its own.

Tool counts: stdio 181, remote 178.

## Power zones — 2026-11-02

`get_power_zones`, on garminconnect 0.3.20's `get_power_zones()`. For each sport
it gives the FTP and each zone's range, in watts and as a percent of FTP, so an
activity's power can be placed in a zone:
- running uses five zones;
- cycling uses seven;
- floors of 0 above zone 1 are zones the sport does not use.

Tool counts: stdio 180, remote 177.

## ECG tools curated from the live reply — 2026-11-02

The first live ECG reply (a 30-second recording from a fenix 8, ECG app 1.1.4)
showed Garmin's fields, so `get_ecg_recordings` and `get_ecg` now curate them
instead of returning Garmin's layout:

- **Each recording:**
  - `ecg_id`;
  - `rhythm` (Garmin's classification, e.g. `SINUS_NORMAL`);
  - `heart_rate_avg_bpm`, `hrv_rmssd_ms`;
  - `wrist`, `symptoms`, `ecg_app_version`, `udi`;
  - the device's name and firmware.
- **Times:** `start_time_gmt`/`_local`, from Garmin's GMT `startTime` epoch and
  the recording's own `timeZoneOffsetInSeconds`.
- **`get_ecg` adds the reading:** `lead` (`Lead I`), `sample_rate_hz` (128), `raw_sample_rate_hz`
  (512), `duration_seconds`, `sample_count`, and when Garmin received and
  analysed the recording (`uploaded_*`, `processed_*`).
- **The waveform** (3,840 samples) comes back only with `include_waveform`.

## Library calls in place of the fork's own — 2026-11-02

- **`get_sensors` and the distance check** read paired sensors through
  garminconnect's `get_sensors()`, which sends the same request
  (`/device-service/sensors`) the tools sent themselves. A real-client test
  pins it.
- **Left as they are:**
  - **Upstream's direct calls** (activity event types, the gear v2 list,
    workout rescheduling, courses, heart rate zones) and **upstream's goals
    workaround**. Changing upstream code only adds merge conflicts. FORK.md now
    states the rule.
  - The goals workaround also sends the same request as 0.3.20's `get_goals`
    but paginates more carefully: it stops on a short page or a repeated one.

## Gear: time on it, days used, activities by type — 2026-11-02

`get_gear` adds, from Garmin's v2 gear records:

- `duration_used_seconds` and `days_used`: the time on each shoe and the days
  it was worn;
- `limit_by`: whether the replacement limit is a distance or a duration, with
  `max_duration_seconds` when a duration limit is set;
- `stats.activities_by_type`, such as `{"running": 10, "walking": 4}`. Only each
  shoe's own v2 record has these counts; the v2 list leaves them out, even for
  active gear. So with `include_stats` (the default), the tool makes one more
  request per shoe.

## Health Snapshot and ECG tools — 2026-11-02

Four tools, in a new `health_snapshots` module, on garminconnect 0.3.20's
methods:

- **`get_health_snapshots`** lists the watch's Health Snapshots in a date range.
  Each gives heart rate, respiration, stress and SpO2 (avg, min and max), HRV
  as RMSSD and SDRR, seconds in each heart rate zone, and the device and its
  firmware. Times come from the record's own GMT/local pair.
- **`get_health_snapshot`** returns one snapshot. With `include_samples`, it
  adds the per-second samples, timed in seconds from the start.
- **`get_ecg_recordings`** and **`get_ecg`** return ECG recordings from the
  watch's ECG app. Garmin serves them from `ghs.garmin.com`, and the library
  sends the account's token there.
  - The reply is returned in Garmin's own layout: its time text is zoned and
    long waveform lists are left out unless asked for.
  - It gets curated once a live reply shows its fields; no account with ECG
    data has confirmed them yet.

Tool counts: stdio 179, remote 176.

## garminconnect 0.3.20 — 2026-11-02

`garminconnect==0.3.20`, up from 0.3.5. The lock changes only the
garminconnect entry; no new packages. The token format is unchanged: token
files written by 0.3.5 load in 0.3.20, and the reverse, so the sessions on the
Railway volume carry over and a rollback needs no volume change.

**What changes in your data:**

- **Timed writes use the profile's time zone, not the server's clock.** On the
  remote server, whose clock is UTC:
  - blood pressure logged without a time was stamped with UTC as local time,
    so an evening reading in New York landed on the next day;
  - a body composition entry for a date was set at UTC midnight (8 PM the
    evening before, in New York);
  - a weigh-in given only a local time got that same time as its GMT time.

  0.3.20 reads the profile's zone (one extra request per client, the first
  time) and stamps these correctly. Weigh-ins logged with no time were already
  right, and hydration is unaffected: the tool always passes a date and time.
- `get_spo2_data`'s `last_7_days_avg_spo2` is a number, no longer text.
- A rejected upload says why (`"Duplicate Activity."`) instead of a dict.

**Behaviour to know about:**

- **A token path that runs through a symlink is refused**, unless root owns
  the link, so a planted link cannot redirect the tokens. The server's message
  now names the link and the real directory to point `GARMINTOKENS` at. The
  Railway volume path has no symlinks (checked in the built image).
- Badge challenge lists need `start` 1 or more (the tools default to 1), and a
  malformed gear id fails before reaching Garmin.

**Checked before this PR:**

- The full suite on Python 3.12 and 3.13, including the real-client tests,
  which now also cover the timed writes, with the server clock in UTC.
- **The Railway image, built from `Dockerfile.remote`, with the volume at
  `/data` and running as `appuser`:**
  - the token path is accepted;
  - an imported session is written owner-only and restored by a fresh session
    manager;
  - the server starts healthy (`/mcp` answers 401, OAuth discovery 200).
- **Token files across versions, offline:**
  - a 0.3.5-written token folder loads, restores and imports (raw JSON and
    base64) under 0.3.20;
  - a 0.3.20-written one loads under 0.3.5.

## History out of the code — 2026-11-01

- **The rule:** comments and docstrings say why the code is as it is, in the
  present tense. History (what the code used to do, when or how something was
  found, dates, PR numbers) lives in this file and in commit messages.
  CLAUDE.md states the rule.
- **The change:** 48 files were reworded to fit it. Each kept the same AST as
  before, docstrings aside, so the code did not change.
- **Kept as they were:**
  - all `FORK:` tags. "FORK: was X" became "FORK: upstream's X is ...";
  - comments upstream wrote, word for word;
  - observations that are evidence for a rule;
  - security finding IDs.

## Ready for a newer garminconnect, still on 0.3.5 — 2026-11-01

Fixes found while assessing garminconnect 0.3.20. Each works on 0.3.5 and on
0.3.20; the version itself is unchanged.

- **Garmin Coach queries go in `params`.** `get_coach_plan_details`,
  `get_coach_plan_progress` and `get_coach_plans` built their query into the
  path. 0.3.20 refuses such a path, which would have broken the first two and
  quietly turned every ended plan in the third into "ended". A plan detail that
  cannot be read is now logged as well.
- **MFA tokens are saved before the profile loads** (`garmin-mcp-auth` and the
  stdio server's credential login). `Garmin.resume_login` also loads the
  profile, and 0.3.20 raises when that fails, so a 429 right after a correct
  code would have lost the new tokens. The client-level resume finishes the
  exchange, the tokens are saved, and a separate login from them loads the
  profile as before.
- **`login_to_garmin`** (stdio auth tool):
  - answers `mfa_required` when Garmin asks for a code. It answered `failed` /
    "Login failed" on both versions, because `Garmin.login` wrapped the tool's
    `MfaRequired`; that now subclasses `GarminConnectAuthenticationError`;
  - saves the tokens before the profile loads, the same order as above. On 0.3.5
    too, a 429 on the profile straight after a correct code lost the tokens.
    When only the profile load fails it answers `tokens_saved`;
  - writes the optional copy at `token_base64_path` as base64 with owner-only
    permissions, as the other two login paths do. It was raw JSON, created
    with the process umask. A failure to write it is now a warning, not a
    failed login.
- **A write error's `upstream_body`** falls back to the response garminconnect
  attaches, when the error message carries only the status (0.3.20 leaves
  Garmin's text out unless it is a plain message).
- **Removed `SessionManager.create_session`**, unused and calling a
  `garmin.garth` that garminconnect 0.3.x does not have.
- **Tests:** `tests/integration/test_garminconnect_client.py` drives a real
  `Garmin` client with only its HTTP session stubbed (tokens, MFA, the Coach
  requests, and a source scan for query strings in request paths), and a
  dependency test holds garminconnect to one exact version, at or above 0.3.5,
  matching `uv.lock`.
- **FORK.md:** the note on the pin said garminconnect's later releases replace
  the fork's garth-based authentication. garminconnect 0.3.5 already has its own
  client (on `curl_cffi` and `ua-generator`) and no garth dependency; garth is the
  fork's own, and 0.3.20 keeps the token format.

## Personal record and sensor times labelled — 2026-11-01

- **`get_personal_record`:** Garmin gives activity records (fastest 1K, mile and
  5K, longest run, the cycling records) no local time; `prStartTimeLocal` is null.
  So `pr_start_time_local` was missing although the tool's description promised
  one, and `date` fell back to the GMT day, a day late for an evening activity.
  Those records are now placed by the profile's time zone (`local_time_zone` says
  so), and `date` is that local day. Day records (steps, goal streaks) keep
  Garmin's own GMT/local pair.
- **`get_sensors`:** `last_connected` is Garmin's GMT time with no zone. It
  matched two runs' GMT ends to the second (2026-11-01 17:30:31, 2026-09-24
  18:02:38). It stays as sent, because the Running page reads it, with
  `last_connected_gmt` and `last_connected_local` (profile zone) beside it, on
  the sensor and on each earlier pairing.

## Times on the day the clocks change — 2026-11-01

New York left daylight saving at 2 AM on 2026-11-01. Day-level payloads took
one offset for the whole day from the day's opening GMT/local pair (-04:00), so
everything after the change read an hour ahead of the wall clock. The last sync
at 4:48 PM showed as `17:48:03-04:00`. The underlying instant was right; the
clock reading was not. Garmin's own steps chart does the same that day.

- **Daily summary** (`get_user_summary`, `get_stats_and_body`), **day series**
  (`get_heart_rates`, `get_stress_data`, `get_all_day_stress`,
  `get_respiration_data`, `get_floors`), **`get_stats`**' latest respiration time
  and **SpO2 hourly rows**: on a day the profile zone's clocks change, each time
  without its own offset is placed by that zone. The payload also gains
  `utcOffsetHoursAfterChange`, `clockChangeGmt`/`clockChangeLocal` and
  `localTimeZone`. `utcOffsetHours` is still the offset the day opened with.
- **Only when the zone is where the watch was:** its offset at the day's opening
  must match the day's own. A day recorded elsewhere keeps its own offset. A
  record's own offset (`timezoneOffset`, or a real GMT/local pair) still wins.
- **Sleep is unchanged.** Garmin labels the night with its own offset, which the
  invariant keeps, even where that offset is the post-change one for a bedtime
  before the change.
- **Also fixed, every day:** a day series' `endTimestampLocal` is the day's end
  (next midnight) beside the GMT time of its last reading, not its pair. Read as
  a pair it got the offset `+02:15`. It is now the wall clock at the zone's
  offset there, or the day's own.

New helpers: `times.clock_change`, `times.zone_offset`, `times.local_wall_clock`,
and a `zone` argument on `times.add_local_siblings`.

## `get_activity`: where the distance came from — 2026-11-01

A fenix 8 took speed and distance from a paired HRM 600 on every run from
2026-09-19 to 2026-10-27. The strap's Pace and Distance were set to Always and
auto calibrate was off. The easy runs checked came out 24–40% longer than
their GPS tracks, and Garmin's summary gave no sign of it: distance, pace and
stride all looked plausible. From 2026-10-29 the watch went back to GPS within
seconds of each start. The cause isn't recorded anywhere Garmin exposes:
firmware didn't change, and neither did any setting the activity file records.

For a run, walk or hike, `get_activity` now reads the activity's FIT file and
adds `distance_check`:

- **`distance_source`:** `gps`, `watch_accelerometer` or `paired_sensor`. A
  paired sensor is named (`distance_source_sensor`, e.g. "HRM 600", from
  Garmin's sensor list) and given a kind (`heart_rate_strap`, `foot_pod`).
  `distance_source_changes` lists switches during the activity. Stretches
  shorter than a minute aren't listed, since the watch's own sensors stand in
  while a strap connects. The source comes from FIT message 22, which Garmin
  doesn't document; `distance_check.py` gives the evidence for reading field 1
  as distance.
- **GPS track:** `gps_track_distance` (the per-second track's own length, with
  account-unit companions) and `recorded_vs_gps_track_percent`.
  `agrees_with_gps_track` is false past 5%, with a `warning`. On live
  GPS-sourced runs the two agreed within 1%. The comparison is skipped when
  fewer than 80% of records have a position. Gaps over 10 seconds (pauses)
  aren't counted as track.

The FIT file costs about half a second for a 25-minute run, about 1.5 s for an
hour, and about 5 s for three hours. Rides and other sports skip the check.
`get_activity` still answers if the file can't be fetched. Tests build real FIT
bytes with a small writer (`tests/fit_builder.py`), so fitparse reads them the
same way it reads a watch's file.

## Devices: Garmin's categories and the scale flag — 2026-10-30

`inspect_garmin`'s first live use answered the device-kind question. Garmin has
no single "watch / scale / strap" field: `deviceTypeSimpleName` is a type name
("Garmin fenix 8", none for a scale), and `deviceCategories` lists what a
device feeds (the fenix 8: FITNESS, WELLNESS, GOLF, OUTDOOR; the HRM 600:
FITNESS, WELLNESS; the Index S2: WELLNESS). `get_devices` now gives
`categories` and `is_weight_scale` (from `weightScale`), and its description
says what `device_type` really is. #72 had described it as the kind.

## `inspect_garmin`: Garmin's raw reply, from a chat — 2026-10-30

A diagnostic tool for checking what a tool leaves out without a script or a PR.

- **`tool` + `arguments`:** runs that read-only tool and returns the replies
  Garmin sent it, as sent, before the tool relabels them. With
  `missing=true`, it also lists the reply fields the output leaves out, with
  how many of each field's values are shown. Ids, owners, images, coordinates
  and device capability flags stay hidden unless `include_noise=true`.
- **`endpoint` (+ `params`):** GETs one Garmin Connect API path that no tool
  calls yet.
- **Narrowing:** `find` (a regex on key names) or `fields` (exact names)
  return only the matching keys, with their paths. Replies cap at ~20 KB; a
  bigger one is summarised by its top-level keys.
- **Read-only:** it runs only read-only tools, never itself. The endpoint mode
  only sends GET to a rooted Garmin path (no host, no `..`, no `//`).
- **Recording:** replies are recorded for that one request only. A contextvar
  in `payload_recording.py` is set by `get_client()` and the stdio proxy, each
  call is recorded once, and the wrapper is never a cache key.
- **Shared comparison:** the field comparison moved from
  `scripts/field_coverage.py` to `garmin_mcp/field_coverage.py`, shared by
  the script and the tool.
- **Display title:** "Diagnostic: inspect Garmin reply". claude.ai groups
  tools by read-only or write, and the title marks it within Read-only.

Tool counts: stdio 175, remote 172.

## Devices: what kind each is, and which tracks activity — 2026-10-30

After #70, `get_devices` showed `is_primary: true` for a watch, a scale and
a heart rate strap. Garmin's `primary` is primary for that kind of device,
so all three are correct. Without the kind, though, the flag read as if each
were the main device. Now:
- `device_type` comes from `deviceTypeSimpleName`. Upstream read
  `deviceType`, which a live device list does not have.
- `is_primary_activity_tracker`, from `primaryActivityTrackerIndicator`,
  marks the one device that counts steps and sleep.
- The description says what `is_primary` means.

## Sleep Coach: recommended bedtime and sleep alignment — 2026-10-30

`get_sleep_summary` and `get_sleep_summary_range` now give Garmin's Sleep
Coach:
- `next_sleep_need_bedtime_start_clock` / `_end_clock`: the recommended
  bedtime for tonight (`sleep_need_*` for the night just slept);
- `sleep_alignment` (ALIGNED, BEHIND…);
- `optimal_sleep_window_start_clock` / `_end_clock`;
- `optimal_sleep_midpoint_clock` and `last_sleep_midpoint_clock`.

Garmin sends these as minutes after local midnight, negative for the evening
before. This was confirmed against the live Sleep Coach screen: 0/20 read
"12:00 AM–12:20 AM", and −80/420 read "10:40 PM ~ 7:00 AM". A `*_clock`
value is a local time of day (`HH:MM`), not an instant, so it carries no
date or offset.

## Devices and the small gaps from the second coverage run — 2026-10-30

- **`get_devices`:** firmware, status and the primary flag now show.
  Upstream reads `softwareVersionString`, `deviceStatusName` and
  `primaryDevice`. A live device list has none of those; it sends
  `currentFirmwareVersion`, `deviceStatus` and `primary`, so all three had
  dropped out. Upstream's names still win where a device has them. (PR #67
  wrongly said the firmware was already shown.)
- **`get_device_settings`:**
  - auto activity detection, overall and per sport;
  - do-not-disturb and start of week;
  - the wrist the watch is worn on;
  - the heart rate zones counted as moderate and vigorous intensity
    minutes, and the counting method;
  - lactate threshold auto-detect;
  - the language, named from Garmin's own list.
- **`get_health_status` and `get_health_status_range`:** Garmin's
  `feedback` for each metric.
- **`get_sleep_summary` and `get_sleep_summary_range`:** what moved the
  sleep need off its baseline (`*_hrv_adjustment`, `*_nap_adjustment`,
  `*_sleep_history_adjustment`, `*_training_feedback`).
- **`get_stats_range`:** each day's `step_goal` and `distance_meters`. The
  output now gets account-unit companions; it had none, which the CI
  contract caught.
- **Activity lists:** time in each power zone (`power_zone_1..5_seconds`),
  plus `max_power_watts` and `normalized_power_watts`.

## Nutrition, devices, weigh-ins, gear: the last coverage gaps — 2026-10-30

From the same field-coverage run.

- **`get_nutrition_summary_between_dates`:** each day now has the rest of
  its totals where logged, as Garmin's food log reports them: fiber, sugar,
  added sugars, saturated, mono- and polyunsaturated and trans fat,
  cholesterol, sodium, potassium, calcium, iron, and vitamins A, C and D.
  It also has the day's goals (`calorie_goal`, `adjusted_calorie_goal`, and
  the carbs, protein, fat and fiber goals). A logged zero is kept.
- **`get_devices`:** `product_name` (e.g. "Forerunner 970") beside a custom
  `device_name`.
- **`get_weigh_ins` and `get_daily_weigh_ins`:** `weight_change_grams` from
  the previous weigh-in, with pounds for US accounts.
- **`get_gear`:** `make` and `model` beside the custom `full_name`. They come
  from Garmin's v2 gear list. The legacy list's `gearMakeName` and
  `gearModelName` read "Other" / "Unknown Shoes" even for gear picked from
  Garmin's catalog, so those placeholders are never shown. A model chosen as
  "Other" gives its typed name. The v2 list holds active gear only and
  ignores a status filter. Retired gear comes from its v2 record by UUID
  (`/gear-service/gear/v2/<hyphenated uuid>`), one request per retired item,
  which also gives its notes.

## Training tools: the fields the summaries left out — 2026-10-30

From the same field-coverage run.

- **`get_training_status`:**
  - `training_paused`: whether Garmin has paused the status for illness,
    rest or travel;
  - `status_since_date`: the day the current status began;
  - `acwr_status_feedback`.
- **`get_hrv_trend`:** each night's baseline band (`baseline_low_upper_ms`,
  `baseline_balanced_low_ms`, `baseline_balanced_high_ms`). The status is
  read against this band.
- **`get_endurance_score`:** Garmin's `feedback` phrase.
- **`get_personal_record`:** each record names the activity that set it
  (`activity_name`, `activity_type`) and when its segment began
  (`pr_start_time_gmt`/`_local`).
- **`get_coach_plans`:** `goal_time_seconds` beside `goal_time`, plus the
  plan's `workout_days` and `long_run_day`. `prePlanWeeklyMileage` and
  `prePlanTrainingPace` stay out until their units are established.
- **Field coverage script:** a tool with a `details` flag is now checked
  with it on. `get_fitnessage_data` already shows its components (body fat,
  resting heart rate, vigorous days and minutes, with targets) when asked.
  The first run listed them only because it hadn't asked.

## Activity tools: the fields the summaries left out — 2026-10-30

From the same field-coverage run.

- **`get_activity`:**
  - stamina (`stamina_start/end/min_available_percent`);
  - respiration (`avg/min/max_respiration_brpm`);
  - `sweat_loss_ml`, with `sweat_loss_fl_oz` for US accounts;
  - `impact_load`;
  - Garmin's training effect messages;
  - temperature at the watch (with °F for US accounts);
  - running dynamics: vertical ratio, ground contact balance, step speed
    loss, grade-adjusted speed (with its pace companion) and minimum power;
  - `location_name`, `time_zone` (the zone it was recorded in) and
    `personal_record`.
- **`get_activities`, `get_activities_by_date` and `get_activities_fordate`:**
  each activity now has:
  - its training effect (aerobic, anaerobic, label, load);
  - time in each heart rate zone (`hr_zone_1..5_seconds`);
  - the fastest km, mile and 5K inside it (`fastest_km/mile/5k_seconds`);
  - `body_battery_impact`, `vo2_max`, intensity minutes, respiration,
    cadence, power, lap count, `location_name` and `personal_record`.
- **`get_activity_splits`:** each lap now has its running dynamics (ground
  contact time and balance, stride length, vertical oscillation and ratio,
  step speed loss), power (max, min, normalized), respiration, temperature
  and elevation range.

`get_gear_activities` stays a mileage audit: name, date, distance and
duration only.

## Health tools: the fields the summaries left out — 2026-10-30

The first live field-coverage run found these, all of which Garmin sends.
Readers had been told, or had concluded, that they did not exist.

- **`get_sleep_summary` and `get_sleep_summary_range`:**
  - Garmin's sleep need for the night (`sleep_need_minutes`, with its
    baseline and feedback) and for the next night (`next_sleep_need_minutes`);
  - `body_battery_change` overnight;
  - `avg_sleep_heart_rate_bpm`;
  - average, lowest and highest respiration;
  - highest SpO2;
  - `breathing_disruption_severity`, `hrv_status`, and the skin temperature
    deviation in °C and °F;
  - Garmin's rating of each part of the score (`deep_sleep_rating`,
    `stress_rating`…), with the stages' `target_range_percent`;
  - the score feedback;
  - naps, each with start and end `_gmt`/`_local` from the nap's own offset,
    its length and its feedback.

  SpO2 average and lowest fall back to `dailySleepDTO` when the SpO2 summary
  block is missing.
- **`get_stats`:**
  - `body_battery_at_wake` and `body_battery_during_sleep`, with Garmin's
    band and feedback;
  - time and share of the day at each stress level (`stress_rest/low/medium/
    high/activity_seconds` and `_percent`);
  - `latest_spo2_percent` and `latest_respiration_brpm`, with their reading
    times;
  - the lowest and highest two-minute average heart rate;
  - floors as height (`floors_ascended_meters`, with feet for US accounts:
    `units` now treats *ascended*/*descended* as height);
  - calories remaining against the goal.
- **`get_training_readiness` and `get_morning_training_readiness`:**
  `feedback_long` and `valid_sleep`. The recovery-time change phrase stays
  out (FORK.md invariant).
- **`get_body_battery`:** Garmin's end-of-day verdict
  (`end_of_day_level_band`, `end_of_day_feedback`, `_long`, and its time).

## Field-coverage check: readable report — 2026-10-30

The first live run listed about 2,000 fields, most of them noise.

- **Noise hidden.** Fields every tool omits on purpose are hidden by default:
  ids, record owners, images, coordinates, Garmin's internal flags, and the
  ~300 device capability flags. The report gives their count, and `--all`
  lists them.
- **False alarms fixed.** These now count as shown:
  - `maximumMeters` shown as `max_distance_km` (*maximum*/*max* and
    *average*/*avg* are one word);
  - a time shown as its date alone under a related key (gear dates, badge
    dates);
  - a value turned into a key (health status metric types);
  - a tenfold scale (lactate threshold speed).
- **`pyproject.toml`.** Dev dependencies moved from the deprecated
  `tool.uv.dev-dependencies` to `[dependency-groups] dev`, so `uv` no longer
  warns. The lockfile is unchanged.

## Field-coverage check — 2026-10-30

`scripts/field_coverage.py` lists, for each read-only tool, the fields in
Garmin's reply that the tool's output leaves out. A curated output cannot
show what it omits. The body battery level was missing until PR #61, and a
reader concluded it did not exist. Upstream's curation (`f060072`) rebuilt
about 40 tools the same way.

Run it locally with real Garmin tokens:

```bash
uv run python scripts/field_coverage.py --output field_coverage.txt
```

How it works:
- **One call per tool.** It calls every read-only tool once and records a
  copy of each reply Garmin sent that tool.
- **Matching.** A field counts as shown when its value is in the output.
  Times match in any zone or form, and common unit conversions count when
  the keys are related.
- **Report.** The report holds field names and counts only, never values.
  Keys that look like data (dates, ids, serials) print as `{key}`.
- **No writes.** It never calls a tool that writes. The analytics tools are
  skipped unless `--include-derived`, since they compute reports rather than
  show a reply.

## `get_body_battery` gives the level as a number — 2026-10-30

The curated summary now carries each day's body battery level, 0-100, from
Garmin's `bodyBatteryValuesArray`. It used to keep only the feedback event's
band ("HIGH"), under the key `body_battery_level`, so a reader could not say
the number. Each day now has:
- `latest_level`, the most recent reading, at `latest_level_time_gmt`/`_local`;
- `highest_level` and `lowest_level` for the day;
- `level_band`, Garmin's word for the level. **Renamed** from
  `body_battery_level`, which read as the number;
- `current_feedback_long` (Garmin's `feedbackLongType`) beside
  `current_feedback`, which Garmin often leaves null;
- `feedback_time_gmt`/`_local`, when Garmin judged the band;
- `start_time`/`end_time` (`_gmt`/`_local`), the span the readings cover.

Local times use the day's own UTC offset, from Garmin's start and end pairs.
On a day the clocks change the two disagree, so the profile zone places each
time and `local_time_zone` names it.

## `get_body_battery` raw option — 2026-10-30

`get_body_battery(raw=True)` returns Garmin's daily body battery report
exactly as sent, as `get_workout_by_id(raw=True)` does for workouts. The
curated summary keeps only the charge, the drain, the events and Garmin's
level band ("HIGH"). One reader concluded from it that the day's number was
unavailable, when it is not. The raw view shows what the summary leaves out.

## Garmin's own time text carries its zone — 2026-10-28

The tools that pass Garmin's payload through kept its time strings exactly as
Garmin wrote them: `2026-10-28T09:59:00.0` for GMT and local alike, so only
the key told a parser which was which. Three of Garmin's own `*Local` fields
in the daily summary (`wellnessStartTimeLocal`, `wellnessEndTimeLocal`,
`latestSpo2ReadingTimeLocal`) had no offset anywhere in the output.
Keeping Garmin's exact strings had been a deliberate choice. It is reversed
here: nothing reads those strings but Claude, and the descriptions already
promised garminconnect-ha's data, not its text format.

`times.zone_garmin_times` now rewrites the text in place. Keys and instants
are unchanged, and epoch numbers stay numbers.
- **GMT values.** `*Gmt`/`*GMT` values end in `Z`, with the `.0` dropped.
- **Local values.** `*Local` values carry their UTC offset. It comes from, in
  order:
  - their own GMT partner;
  - the record's `timezoneOffset`;
  - the day's offset;
  - failing those, the profile's time zone. Hydration's
    `lastEntryTimestampLocal` takes this path and says so in `localTimeZone`.
- **Series rows.** Columns that the row descriptor names as GMT end in `Z`;
  floors uses this.
- **FIT values.** FIT `date_time` values end in `Z`; `local_date_time` values
  are the watch's clock, as their `profile_type` says.
- **Also.** The sleep data's unlabelled SpO2 `epochTimestamp` is verified GMT
  and now ends in `Z`.

Applies to:
- daily summary (`get_user_summary`, `get_stats_and_body`)
- body battery events
- sleep data
- stress, all-day stress, heart rates, respiration and floors
- step buckets
- all-day events
- hydration
- typed splits and split summaries
- FIT messages

**CI check.** Time text without `Z` or an offset in Garmin's payloads now
fails the check, with the exceptions listed with their reasons (calendar
dates written as midnight, gear service dates). Removing any one of the nine
zoning steps fails it.

Suite: 1683 passed.

## Descriptions name the time fields their tools add — 2026-10-28

The 2026-10-28 daily-summary change added `*Local` siblings and
`utcOffsetHours`, but the tool descriptions did not mention them, so a reader
of the tool list could not know to use them. Now:
- **`get_user_summary` and `get_stats_and_body`** say that Garmin's own values
  are kept as sent and carry no zone marker, and point to the added fields:
  each `*Local` with its offset, and `utcOffsetHours`.
- **Typed splits and split summaries** name `endTimeLocal`.
- **`get_user_profile`** names `firstbeat*TimeLocal` and `localTimeZone`.

A sweep check now fails when a tool's output contains `utcOffsetHours`,
`local_time_zone`, `localTimeZone` or `utc_offset_hours` but its description
does not name the field. It caught the profile tool's omission while this
change was being made.

A review elsewhere also reported three other descriptions as outdated:
recovery `as_of`, running tolerance in km only, and skin temperature in °C.
The served code already had all three updated; that client had kept the
descriptions from when it first connected.

Suite: 1679 passed.

## Local times beside Garmin's GMT times in the daily summary and splits — 2026-10-28

`get_user_summary` and `get_stats_and_body` pass Garmin's daily summary
through. Its GMT times came with no local time beside them, so a sleep at
3:17 GMT read as 3:17 local instead of 11:17 PM the evening before:
- the body battery event list (`eventStartTimeGmt`, `eventUpdateTimeGmt`)
- the body battery feedback events (`eventTimestampGmt`)
- `lastSyncTimestampGMT`
- `latestRespirationTimeGMT`

`get_body_battery_events` had this fixed already; these two tools did not.

What each tool now adds:
- **The daily summary tools.** A `*Local` sibling beside each of those times,
  and the day's `utcOffsetHours`. Each event uses its own `timezoneOffset`;
  the rest use the day's offset, from Garmin's
  `wellnessStartTimeGmt`/`wellnessStartTimeLocal` pair.
- **Typed splits and split summaries.** Garmin sends `startTimeGMT` with a
  local time but `endTimeGMT` alone. Each split now also gets `endTimeLocal`,
  at its own offset.
- **The profile.** `firstbeat*TimeGmt` gains a `*TimeLocal` in the profile
  zone.

**The CI guard missed this.** It checked times only under the keys our code
writes. Now, in Garmin's own payloads, a `*Gmt`/`*GMT` time needs a local
time beside it or a `utcOffsetHours` above it. The sweep's payloads gained
the audited GMT-only fields, and its stand-in returns a fresh copy per call.
Tools label payloads in place, and a shared payload had let one tool's labels
hide another's missing ones.

Suite: 1678 passed.

## One sensor per strap: Garmin's sensor serial is per pairing — 2026-10-28

`get_sensors` listed the athlete's one HRM 600 three times. It de-duplicated
by `serialNumber`, but that number belongs to each pairing record, not to
the strap: a re-paired strap returns a new one. Two of the three records
were the same report repeated, and the third was an older pairing (93% on
Sept 24, against 83% on Oct 27).

Records of the same model (name, type and manufacturer) are now one sensor.
It shows the most recently connected record's battery and contact, with
`earlier_pairings` listing the older records' last contact and battery. Two
straps of the same model would show as one sensor with an earlier pairing,
since Garmin's record carries no hardware serial to tell them apart. The
tool description says so.

Suite: 1672 passed.

## CI guard for account units and explicit times — 2026-10-28

The fourth PR from the read-only audit. It keeps that audit's findings from
coming back.

- **`tests/units_times_contract.py`** holds the contract's checker and its one
  list of exceptions, each with its reason. On a statute_us account, every
  metric field must carry the companion the converter would add. The
  converter's own rules decide, so the two cannot drift apart. Every curated
  time, as ISO text or an epoch, must name its zone.
- **`tests/conftest.py`** runs the checker on every tool call the suite makes
  for a US account.
- **`test_units_times_sweep.py`** calls every read-only remote tool once.
  - It uses a Garmin stand-in whose payloads have the audited keys and
    synthetic values; no athlete data is stored.
  - It fails if a read-only tool is missing from its table.
  - It fails if a tool expected to return data falls back to text, which
    would let the check pass vacuously.
- **`test_units_times_contract.py`** scans the tool modules' source for
  time-like keys without `_gmt`/`_local`, so a bare `start_time` cannot return
  even in code no test reaches.

As a check, five of the audit's bugs were reintroduced one at a time: body
battery's bare `start_time`, unwrapped `get_stats`, unwrapped typed splits,
the server-clock device upload time and the bare sleep epoch. The guard
alone caught each.

**Found by the guard and fixed:**
- **Decimal hours.** `recovery_time_hours` (readiness), `remaining_hours`
  (recovery) and `sleep_hours` (sleep summaries) now carry h:mm text, so
  10.2 h reads 10:12, not 10:20.
- **Personal-record dates.** A personal record's `date` no longer passes a
  space-separated timestamp through whole.

**Exceptions:** the five fields whose zone is not established, plus
`last_sync_time` (never seen in a live payload) and FTP's `calendar_date`
stamp, now each listed with its reason.

Suite: 1670 passed.

## Account units for the remaining tools; skin temperature named a deviation — 2026-10-28

The third PR from the read-only audit. It extends the account-unit companions
from 2026-10-28 to the tools the first pass did not cover.

**New rules** (`units.py`):
- **Temperatures.**
  - **Fahrenheit for US accounts only.** The watch's sensor sends °C under
    keys that don't say so: typed splits showed `averageTemperature: 25` on a
    63 °F day. A US account now gets `averageTemperatureFahrenheit: 77.0`, and
    the curated `*_temp_c` fields get `*_temp_f`.
  - **Differences.** A range or deviation converts by ×1.8 with no +32.
  - **Other accounts.** Statute UK and metric keep Celsius.
- **Centimeters.** Stride length and vertical oscillation get inches on
  statute accounts.
- **Raw meter keys.**
  - `totalDistanceMeters` → `totalDistanceMiles`
  - `maximumMeters` → `maximumMiles`
  - `floorsAscendedInMeters` → `floorsAscendedFeet`
- **Decimal hours** get h:mm text (`_hm`).
- **Grams under raw keys.**
  - **Pounds only where verified.** `add_gram_masses` adds pounds for
    payloads known to hold grams. Garmin uses `weight` for grams in body
    composition and for kilograms in the FTP payload, so the key name alone
    never decides.

**Now covered:**
- **Health:**
  - `get_stats`, `get_daily_steps`, `get_weekly_steps` and `get_user_summary`:
    distance and floors.
  - `get_stats_and_body` and `get_body_composition`: weight, bone and muscle
    mass in grams → `*Lb`.
  - `get_hydration_data`: `*InFlOz`, only when the profile's own hydration
    unit is not milliliters. The athlete's US account logs water in ml.
  - `get_energy_balance`: kg changes → lb.
  - `get_acclimation`: altitudes → feet.
- **Activities:**
  - `get_activity_fit_data`: all metric fields.
  - `get_activity_gear`: maximum distance.
  - `get_activity_exercise_sets`: set weights from grams → `weightKg`/`weightLb`.
  - `get_activity` and the raw splits: stride and oscillation in inches,
    watch temperature in °F.
- **Profile and nutrition:**
  - `get_user_profile`:
    - weight in grams → `weightLb`;
    - height in cm → `heightInches` and `heightFeetInches`;
    - `lactateThresholdSpeed`, which is m/s ÷ 10, → `lactateThresholdSpeedMps`
      and its pace;
    - `firstbeat*Timestamp`, in seconds since FIT's 1989 epoch (read as Unix
      time it lands in 2006) → `firstbeat*TimeGmt`.
  - `get_nutrition_daily_settings`: weight targets in grams → `*Lb`.
- **Records and challenges:**
  - `get_personal_record`: distance and elevation records gain
    `distance_meters`/`elevation_meters` with companions. Pool swims are
    excluded.
  - Badge challenges: distance and elevation badges gain
    `progress`/`target_distance_meters` with companions.
  - Virtual challenges: `progress_miles`/`target_miles`.
  - `get_goals`: distances.
- **Calendar and workouts:** `get_calendar_events`, `get_workouts`,
  `get_scheduled_workouts` and the Garmin Coach workout list:
  distances/estimated distances.
- **Analytics:** baselines, anomalies and custom reports gain h:mm beside
  decimal hours (6.37 h is 6:22, not 6:37).

**Renamed:** skin temperature is a deviation from the baseline, so
`skin_temperature_celsius` → `skin_temperature_deviation_celsius`, and
Garmin's `skin_temp_f` (its type name passed through) →
`skin_temperature_deviation_fahrenheit`.

Also: the profile settings are read once per Garmin session for both the
time zone and the hydration unit (`profile_settings.py`).

Tests: `test_more_account_units_tools.py` and new cases in `test_units.py`.
Each of the deliberate breakages was caught. Suite: 1660 passed.

## Times name their zone; local from the record, then the profile — 2026-10-28

The read-only audit found 27 tools returning times with no zone, and the
same key meaning different zones across tools. Body battery printed its GMT
event start as a bare `start_time`, so a 2:37 PM run read as 6:37 PM. The
activity lists used `start_time` for local time while `get_activity_fit_data`
used it for UTC, four hours apart for the same run. `sleep_start` was a GMT
epoch in the sleep summaries and local text in the HRV tool. Several tools
used the server's clock, which is UTC on Railway.

**The rule** (`times.py`):
- **GMT** goes under `*_gmt`, as ISO ending in `Z`.
- **Local time** goes under `*_local`, as ISO with its UTC offset. It comes
  from the record's own offset when Garmin gives one: `timezoneOffset`, a
  `*Local` beside the `*GMT`, or the FIT activity message.
- **Otherwise it comes from the Garmin profile's `timeZone`**, named in
  `local_time_zone`.
- **"Today"** for defaults is the profile zone's date.

The profile zone is read once per Garmin session; `tzdata` is now a
dependency.

**Renamed or reformatted fields** (old name, then new):
- **Body battery:** `start_time` → `start_time_gmt` + `start_time_local`.
- **Activity lists** (`get_activities`, `get_activities_by_date`,
  `get_activities_fordate`, `get_gear_activities`, and the delete preview):
  `start_time` (local) → `start_time_gmt` + `start_time_local`.
- **`get_activity`:** `start_time_gmt`/`start_time_local` are now ISO with
  `Z` and the offset.
- **Laps and lengths:** `start_time_gmt` is ISO `Z`, and `start_time_local`
  is new (profile zone).
- **`get_activity_fit_data`:**
  - `start_time`/`end_time` → `*_gmt` + `*_local` (the watch's own offset).
  - Per-sample `timestamp` → `timestamp_gmt`.
  - `utc_offset_hours` is new.
- **Sleep summaries:** `sleep_start`/`sleep_end` (GMT epochs) →
  `sleep_start_gmt`/`_local`, `sleep_end_gmt`/`_local`.
- **`get_hrv_data`:**
  - `sleep_start`/`sleep_end` (local text) → `*_gmt` + `*_local`.
  - Readings' `time` → `time_gmt` + `time_local`.
- **Recovery:** `as_of` and its duplicate `timestamp` → `as_of_gmt` +
  `as_of_local`.
- **Readiness:** `timestamp` → `timestamp_gmt` + `timestamp_local`.
- **SpO2:**
  - `latest_reading_time` → `*_gmt` + `*_local`.
  - `hourly_averages` are labelled rows: `hour_start_gmt`/`_local`,
    `avg_spo2_percent`.
- **Weigh-ins:** `timestamp_gmt` (epoch ms) → ISO, plus `timestamp_local`.
- **Weather:** `issue_time` → `issue_time_gmt` + `issue_time_local`.
- **Device:** `last_upload_time`, which was in the server's zone with no
  label → `last_upload_time_gmt` + `_local`.

**Raw payloads** keep their shape and gain siblings:
- **Body battery events:** `eventStartTimeLocal` and `utcOffsetHours` per
  event.
- **Sleep data:** `sleepStartGmt`/`Local` and `sleepEndGmt`/`Local`. Garmin's
  `*TimestampLocal` epochs are the wall clock written as UTC.
- **Body composition:** `measuredAtGmt`/`Local`.
- **Step buckets:** `startLocal`/`endLocal`.
- **Stress, heart rate, respiration and floors:** `utcOffsetHours`.

**Fixed along the way:**
- **FIT weigh-in date.** The W/kg weigh-in lookup used the UTC date, so a
  run after 8 PM in New York took the next day's weight.
- **New weigh-in timestamp.** `add_weigh_in_with_timestamps` with no
  timestamp stamped "local" with the server's clock, so an evening weigh-in
  landed on tomorrow.
- **Analytics default end date.** It is now the athlete's today.
- **Daily stats.** `get_stats_range`'s partial-day flag and
  `get_energy_balance`'s today exclusion follow the athlete's day.
- **Recovery fallback.** Its "today" check follows the athlete's day too.

**Left as they were, because their zone is not established:**
- workout `created_date`/`updated_date`
- sensor `last_connected`
- lactate threshold `speed_hr_date`/`power_date`
- fitness age `last_updated`
- badge `earned_date`

Tests: `test_times.py` and `test_explicit_times_tools.py`, built from the
athlete's real values. 38 deliberate breakages of the new code were each caught. Suite: 1615 passed.

## Wrong values fixed: progress units, two record labels, empty FTP — 2026-10-28

Found by auditing every read-only tool against a live account.

- **`get_progress_summary_between_dates` reported Garmin's raw units.**
  Measured against a run with known totals, the endpoint sends distance and
  elevation gain in **centimeters** and duration, moving duration and elapsed
  duration in **milliseconds**. Read as meters, a month of running (40.45 mi)
  looked like 6,510 km. Values are now converted to meters and seconds, and a
  new `unit` field names the unit. Distance gets `sum_miles`/`avg_miles`/...
  on a statute account (`sum_km` on a metric one), elevation `sum_feet`, and
  durations `sum_hms`. A metric the tool has not verified is passed through
  with `unit: "unknown"`. Calories were already corrected.
- **Personal record type 10 was "Fastest 100K Cycling" as a time**, so a 2014
  ride showed 100 km in "2:57". The value, 177.19, is an average over 1,200
  one-second samples: it is the **best 20-minute power**, now shown as
  "177 W". **Type 16**, the weekly goal streak, is counted in weeks, not days.
- **`get_cycling_ftp`** returned a bare `{}` when Garmin's answer held no FTP;
  it now says "No cycling FTP data found".

Tests: the progress-summary test that asserted durations pass through
unchanged encoded the wrong unit (its fixture value was invented); it is
replaced by tests built from the live run's raw values. 12 deliberate
breakages were each caught. Suite: 1545 passed.

## Account units beside the metric values; pace text for workouts — 2026-10-28

Garmin's API sends meters, m/s, meters of elevation and grams or kilograms
whatever the account's unit setting (only activity weather follows it). The
tools passed them through, so answering "what was my pace" on a US account meant
dividing 26.8224 by a speed and turning the result into minutes and seconds,
which is easy to get wrong.

**Output:** every metric field keeps its name and value, and gets a companion
right after it in the account's units:

| account | distance | speed / pace | elevation | weight |
|---|---|---|---|---|
| `statute_us` | `_miles` | `_speed_mph`, `_pace_per_mile` | `_feet` | `_lb` |
| `statute_uk` | `_miles` | `_speed_mph`, `_pace_per_mile` | `_feet` | kept in kg |
| `metric` | `_km` | `_speed_kmh`, `_pace_per_km` | already meters | already kg |

Garmin's raw split payloads get the same in camelCase (`distanceMiles`,
`averagePacePerMile`, `elevationGainFeet`). Pace is m:ss, rounded half up to the
second. Applied to `get_activity`, `get_activities`, `get_activities_by_date`,
`get_activities_fordate`, `get_activity_splits`, `get_activity_typed_splits`,
`get_activity_split_summaries`, `get_weigh_ins`, `get_daily_weigh_ins`,
`get_gear`, `get_gear_activities`, `get_running_tolerance`,
`get_running_tolerance_trend`, `get_lactate_threshold`, `get_courses`,
`get_course_details` and `get_workout_by_id` (pace targets as
`target_pace_low_per_mile`, distance steps as `end_condition_value_miles`).
`get_activity` also gains `avg_moving_speed_mps`, the speed behind Garmin's
"Avg Moving Pace", and the three activity-list tools gain `avg_speed_mps`, so
each listed run has a pace. Gear miles come from Garmin's meters, not the rounded km.
Swims keep meters, since Garmin shows pool units and pace per 100. An unknown
unit system adds nothing. The unit system is the profile's measurement setting,
which garminconnect caches at login, so this adds no Garmin calls; a change in
Garmin Connect reaches the remote server within the hour (next session restore).

**Input:** `upload_workout`, `upload_workouts` and `schedule_workouts` (inline
`workout_data`) accept pace text in a `pace.zone` target's bounds —
`"10:30/mi"`, `"10:30 min/mi"`, `"5:00/km"`, `"5:00 per km"` — and send Garmin
the m/s it expects. The unit is required: a bare `"10:30"` is rejected before
upload, since it could be per mile or per km. The whole workout is checked
before any step is changed. Numbers and numeric strings pass through as before.
The `create_*_workout` builders take heart-rate targets only and are unchanged.

Tests: 77 new (`test_units.py`, `test_account_units_tools.py`), through the real
tool calls; 26 deliberate breakages of the new code were each caught.
Suite: 1536 passed.

## Recovery snapshot types documented; docs audited — 2026-10-28

Documentation only; no behaviour change. The recovery tools described snapshots
as coming at wake-up, after an activity and after a nap. Sunday 2026-10-25 showed
a third type: `UPDATE_REALTIME_VARIABLES`, a mid-day update that records the
countdown — 10.2h in the post-run snapshot at 14:54, 5.8h at 19:14 (with
`ENERGIZING_NAP` feedback). No nap-specific type has been seen: in the three days
observed, naps showed up in the feedback text instead. The tool description, code comments and FORK.md now list the observed
types and say a value holds until the next *snapshot* rather than the next
event, since Garmin sometimes records the countdown itself. The latest-snapshot
lookup from 2026-10-28 already takes these, whatever their type.

**Documentation audit after the day's changes:**

- `OPERATIONS.md` records the 2026-10-14..10-27 Actions halt: an approval pending
  on the GitHub account stopped every workflow while all repository settings and
  the workflows API looked normal. Symptoms, a one-line check, and the recovery
  (halted events are not replayed — push to each open PR). It also records the
  stateless transport under the Railway deployment.
- `CLAUDE.md`'s post-merge invariant checklist adds the `mcp>=1.30.0` floor, the
  stateless remote server, and recovery hours from `recoveryTime`.
- `README.md` notes that `GARMIN_MCP_STATELESS_HTTP` applies to upstream's
  single-user HTTP mode only; the remote server is always stateless and never
  reads it.

Also checked against Garmin Connect's own pages for 10-25 and 10-26: every value
matches. Garmin rounds hours down (2.5h shows as "2h") and, for a past day, its
web page shows only the wake-up snapshot, while the tools return all of them.

## Current recovery no longer "unavailable" in the evening — 2026-10-28

Right after the recovery fix went live, `get_recovery_time_remaining` called
without a date returned `state: "unavailable"` at 8:20 PM in New York, while a 72h
snapshot from that afternoon was current. With no date, it looked up the
**server's** date (upstream #469: "Today uses the server's local date"). Railway
runs on UTC, so from 8 PM Eastern (7 PM in winter) until midnight it is already
tomorrow there; and overnight, until the wake-up snapshot exists, "today" has
none either.

**Fix:** with no date, the tool now reports the most recent snapshot, on whatever
day it was taken, marked `resolved_as: latest_snapshot` — consistent with how
Garmin works: a snapshot holds until the next wake-up, activity or nap. Snapshots
are filed under the athlete's local calendar date, which only moves forward and
is always within a day of UTC, so it checks UTC tomorrow, today and yesterday,
newest first, and takes the first with snapshots. No timezone lookup, and no
assumption about where the server or the athlete is; a date in the athlete's
future simply comes back empty (verified live). A failed lookup on a newer date
is reported in `source_errors`, since the result may then not be the latest.
Only if nothing is found within a day does it fall back to upstream's
activity-based estimate. An explicit `date` behaves as before.

Tests: the live evening case (00:20 UTC = 20:20 EDT), daytime, newest date
winning, an athlete east of UTC found on UTC tomorrow, a failed newer lookup,
nothing in range, and the tool's no-date call — which fails on the old default.
Suite: 1459 passed.

## mcp 1.30.0 and certifi 2026.10.23; remote runs stateless — 2026-10-28

Five advisories published after the 2026-10-14 audit, all already present on
`main` (none introduced by the 2026-10-27 sync):

| package | advisory | reaches this server? |
|---|---|---|
| mcp 1.29.0 | CVE-2026-59951 — stateful Streamable HTTP never reclaimed sessions | **yes**: remote ran stateful Streamable HTTP. OAuth limits who can open sessions, not how many a token holder can |
| certifi 2026.7.22 | PYSEC-2026-4320 — compromised emSign root CA | **yes**: every outbound Garmin call trusts the bundle (exploitation needs an on-path attacker) |
| mcp 1.29.0 | CVE-2026-116684 — bearer token audience unchecked | no: combined authorization + resource server, issuing tokens only for itself |
| mcp 1.29.0 | CVE-2026-116685 — client follows cross-origin redirects | no: client-side; the server is never an MCP client |
| mcp 1.29.0 | CVE-2026-116686 — client fetches output-schema `$ref`s | no: client-side |

**Fix:** `mcp` 1.30.0 (floored in `pyproject.toml`) and `certifi` 2026.10.23.
`remote.py` now passes `stateless_http=True`: no sessions are kept, so there is
nothing to accumulate, and 1.30.0's 30-minute idle expiry — which upstream saw
make claude.ai report the first call after a quiet spell as failed — cannot
occur. No tool uses session state; callers are identified per request by bearer
token.

**Verified before committing,** on 1.30.0:

- `oauth_claude` monkeypatches SDK internals, the main risk in an SDK bump. Over
  HTTP against the real app: the authorization-server metadata still advertises
  `none`, an unauthenticated `/mcp` request still gets 401 with the
  `resource_metadata` challenge, a bad token gets `invalid_token`, and the
  security headers are present.
- A new end-to-end test, `tests/integration/test_remote_end_to_end.py`, boots
  the real remote `main()` in a subprocess and drives authenticated MCP requests
  — two users, four concurrent sessions, one tool through `get_client(ctx)` and
  one through the module-level proxy — through the OAuth middleware, transport,
  worker threads and client resolution. Each caller got only their own data;
  handing every caller the same client fails it, and so does turning stateless
  off. It also pins both claude.ai OAuth behaviours above.

`test_project_dependencies` now checks the `<2` cap and the 1.30.0 floor rather
than one literal constraint string. Suite: 1452 passed; `pip-audit` clean.

## Recovery hours no longer zeroed by Garmin's change phrase — 2026-10-27

**72 hours of recovery was reported as 0.** After a run, Garmin Connect showed
"Recovery Time 72h, High Need" while `get_training_readiness` reported
`recovery_time_hours: 0.0` and `get_recovery_time_remaining` reported
`remaining_hours: 0.0`, `state: "recovered"`. Anything reading those tools would
have cleared a hard session the day after hill repeats.

The cause came in with upstream's recovery-time feature (`f4fc10b`) and is still
present upstream after #469: when a snapshot's `recoveryTimeChangePhrase` was
`REACHED_ZERO`, the hours were set to 0 whatever `recoveryTime` said, on the
premise that Garmin then keeps a stale minute value.

The real payload, captured from Garmin Connect's web client, shows otherwise:

| snapshot | `inputContext` | `recoveryTime` | phrase | recovery factor |
|---|---|---|---|---|
| 08:03 | `AFTER_WAKEUP_RESET` | 1 min | `NO_CHANGE_SLEEP` | 99 (GOOD) |
| 15:01 | `AFTER_POST_EXERCISE_RESET` | **4320 min = 72h** | `REACHED_ZERO` | 10 (POOR) |

The phrase describes what changed at the event that produced the snapshot — the
morning's last minute running out before the run — not the value now. When
recovery has drained, Garmin sends the low value itself. Garmin Connect has no
display text for the phrase and shows hours from `recoveryTime`. The athlete
confirmed waking with zero recovery needed, so the morning value was right both
before and after this change.

**Fix:** recovery hours always come from `recoveryTime`, and the coarse `state`
from the hours alone. The phrase is still reported as `change_phrase`.

**Also:** `recovery_score` is renamed `readiness_score` — it was always the
Training Readiness score (20 on a day with 72h to go). `get_recovery_time_remaining`
now reports `input_context`, the event behind the snapshot: Garmin recomputes
recovery at wake-up, after activities and after naps, and the value holds until
the next one. It is deliberately not decayed into a live countdown between
events, since Garmin revises it at each.

Tests: two built from the real snapshots (IDs replaced), confirmed to fail on the
old rule with `0.0 == 72.0`; upstream's tests that encoded the rule now assert the
phrase is ignored. Suite: 1447 passed.

## Upstream sync 2026-10-27 — 33 commits

Syncs Taxuspt/garmin_mcp through `a2ca5fc` (2026-10-14 .. 10-20).

**Taken from upstream:** `push_workout_to_device` and `reschedule_workout`;
confirmation previews on `delete_weigh_ins`, `delete_custom_food` and
`delete_food_log`; ~20 correctness fixes, including zero values no longer
dropped from training metrics, `get_endurance_score` no longer crashing on a day
without a score, VO2 measurement dates kept, Garmin HTTP failures classified
before hints are added, cycling data kept in analysis, and GPX coordinates
written as plain decimals; auth robustness (saved tokens survive a failed
optional export, `garmin-mcp-auth --diagnose`); recovery snapshots labelled with
`as_of` and `value_type` (#469); tool profiles (`GARMIN_TOOL_PROFILE`) and bearer
auth for upstream's own single-user HTTP mode.

**Not fixed upstream, and not by this sync:** `get_training_readiness` and
`get_recovery_time_remaining` report 0 recovery hours whenever Garmin's
`recoveryTimeChangePhrase` is `REACHED_ZERO`, discarding the real value. Seen
live on 2026-10-27: 72h reported as 0h after a run. Fixed separately.

**Worker threads and per-caller identity.** Upstream now runs every tool body on
an anyio worker thread inside a fresh event loop (#449), and the remote server
registers through the same `_ToolFilter`, so every remote call now does too. The
remote server identifies the caller from a per-request context variable, which
has to cross both hops. Tested before merging: four concurrent calls from two
callers each saw their own token, while a plain `threading.Thread` lost it. A new
contract test pins this and was confirmed to fail on the plain thread.

**Merge breakage git did not report**, fixed by adopting upstream's text:
`get_power_duration_curve` kept a call to a local `client` that upstream's side of
a hunk had removed (`NameError` on every power-curve request). Upstream also
dropped the `client` argument from `_get_rider_weight_kg` and
`_get_activity_type_mapping`; all callers were aligned and checked with a
call-arity scan.

**Two upstream tests adjusted for this fork:**

- `test_garmin_proxy` expected garminconnect 0.3.2's exception type for a 401 or
  429. Under the 0.3.5 pin the library already narrows those to
  `GarminConnectAuthenticationError` and `GarminConnectTooManyRequestsError`, so
  the expected type is now a parameter. The proxy's hints were already correct.
- `test_live_auth_is_excluded_from_ci` flagged two upstream modules as doing a
  real Garmin login. Both build a credential-free `Garmin()` and mock its
  transport on the next statement, so they never contact Garmin. The detector
  now exempts exactly that pattern and nothing else (parametrized cases pin it),
  rather than those tests being pushed out of CI.

Kept from this fork: the `garminconnect==0.3.5` pin, remote-mode GPX handling
(upstream's decimal fix ported into it), stdio-only auth tools and
`delete_activity`. Tools: stdio 172 → 174, remote 169 → 171. Tests: 1077 → 1445.

## A cancelled Coach plan no longer reads as completed; course activity type — 2026-10-14

**`get_coach_plans` reported a quit plan as `"status": "completed"`.** The first
cancelled plan these tools have seen (1789330190, quit before its 2026-11-26
race day) showed Garmin files quit plans under its `/completed` list and sets
`planCompleted: true` on them; only a non-null `quit` tells them apart. The tool
took its status from which list a plan came from, so a cancelled plan read as
finished. It now reports `active`, `completed`, `quit`, or `ended` — the last
when a plan is over but `quit` cannot be read, rather than guessing "completed".
`quit` is read from the list entry when present; the list's shape is unverified
(its fixture is a trimmed sample), so otherwise it comes from the plan-detail
payload, where it was observed. `get_coach_plan_details` now documents that its
`plan_completed` is also true for a quit plan.

**`get_course_details` returned `activity: null`** for a course `get_courses`
lists as running. The list carries an `activityType` object; the detail
evidently does not, and the course save response carries a numeric
`activityTypePk` instead. The tool now reads either shape, adds the raw
`activity_type_id`, and names the type only when the id is one `upload_course`
knows. Which shape the detail payload uses is confirmed once this deploys.

The pace-unit note now records that the plan was quit, so the unit can no longer
be settled from this account.

## oauthlib 3.3.1 → 4.0.0 (CVE-2026-49265) — 2026-10-14

The weekly audit went red on `oauthlib 3.3.1` (PYSEC-2026-4114 /
CVE-2026-49265): a timing side-channel in oauthlib's OAuth2 authorization-server
PKCE check. Already present on `main` before the 2026-10-14 sync — a newly
published advisory, not a regression. This server never reached the flawed code
(oauthlib arrives only through garth → requests-oauthlib, as an OAuth1 *client*),
but the fix is now taken rather than excepted.

A major version on the Garmin login path looked risky, and an exception was
drafted on that basis. Diffing the two releases showed otherwise, so it was
withdrawn before review:

- every module on garth's OAuth1 client path — `oauth1/rfc5849/__init__.py`
  (`Client`), `signature.py`, `parameters.py`, `utils.py` — is **byte-identical**
  between 3.3.1 and 4.0.0;
- the only other change garth's path touches is one added `"resource": None`
  default in `common.Request`, an OAuth2 parameter OAuth1 signing never reads;
- both of 4.0.0's breaking changes are in OAuth2 provider code nothing here
  loads.

Confirmed end to end: the same OAuth1 request, signed through `requests_oauthlib`
with a fixed nonce and timestamp, produces an identical `Authorization` header
under both versions. Suite green; the audit is clean with no exception.

The audit policy in `security.yml` and `OPERATIONS.md` now also says to prefer
the fix and to diff a release over the paths this repo runs before calling a
bump risky — and that any exception must state what ends it.

## Upstream sync 2026-10-14 — 54 commits; courses fixed; remote gets annotations

**Course viewing was broken on every course.** `get_course_details` and
`download_course_gpx` read `data.get("coursePoints", [])`. The default only
applies when the key is *absent*; Garmin sends `"coursePoints": null` for a
course with no custom waypoints, so both tools crashed with `'NoneType' object
is not iterable`. Reproduced live on all four courses on the account, including
one from 2013. Fixed upstream (`c9cccf5`, their #377) and taken here.
`upload_course` also saved 5 of its 8 activity types under the wrong Garmin
sport (walking as "other", road biking as street running); fixed in `3c24deb`.

**Taken from upstream:** 4 new tools (`delete_activity`, `set_activity_exercise_sets`,
`create_run_interval_workout`, `get_recovery_time_remaining`); tool effect
annotations; ~30 correctness fixes, several of which change figures already
being read (lactate-threshold speed units, calendar `distance_meters`, morning
readiness fields, intensity-minute totals, bike power counted in running power
curves, wrapped-around negative lap distances, record-timestamp analysis); a
"may have committed" report for a 5xx after a write; stricter date validation;
full workout-library paging; urllib3 2.8.0 and PyJWT 2.15.0.

**Kept from this fork:** the `garminconnect==0.3.5` pin (upstream is on 0.3.2);
the remote-mode GPX path handling (see below); the stdio-only auth tools. Upstream
replaced the `.dockerignore` → `.gitignore` symlink with a standalone file; taken,
with this fork's exclusion of captured live-Garmin fixtures (personal data) and
`.mcp.json` restored, since the stdio `Dockerfile` copies `tests/`. Railway's
`Dockerfile.remote` copies only `src/` and the lock, so the deploy was unaffected.
Upstream's `0273d07` independently made the same Coach-curation fix as this
fork's 2026-09-19 change, so upstream's text was taken and the region no longer
diverges.

**Remote now registers through `_ToolFilter`, the wrapper stdio uses.** Before,
`remote.py` registered on the bare FastMCP app, which meant two upstream fixes in
this range would never have reached the Railway server:

- no effect annotations, so claude.ai could not tell `delete_workout` from
  `get_activities`;
- FastMCP's automatic structured output, which re-wraps every JSON string a tool
  returns as `{"result": "<escaped json>"}` and doubles the payload (upstream
  `8163e3a`, their #331).

The new `remote.register_remote_tools()` is the single place the remote tool set
is defined; `main()` and the tests both call it, so documented counts are what is
served.

**`delete_activity` is stdio-only.** Irreversible, and an activity is training
history that Coach grades and every load and analytics figure depends on. It is
withheld through `REMOTE_EXCLUDED_TOOLS`, which fails closed: a name matching no
tool raises at startup rather than letting a renamed tool through.

**GPX download ordering.** Upstream's `download_course_gpx` resolves the output
path and runs `os.makedirs()` before anything else. Merged naively, that would
create directories on the server's disk in remote mode even with no
`output_path`. The remote check now runs first, and remote returns the GPX
inline as before. The JSON `name` is now the plain course name; it was
previously XML-escaped (`Rock &amp; Roll`).

**Merge hazards caught that git did not report.** Taking upstream's side of a
hunk that changed a helper's signature (`_is_already_scheduled`,
`_put_activity_update`) or dropped a local our code still used
(`schedule_week`'s `client`) left code *outside* the hunk inconsistent with it —
a clean merge that raises `NameError` or `TypeError` on first call. Before
repair that broke `schedule_week`, `schedule_workouts`, and the activity edits
that go through `_put_activity_update` (description, event type, feel and
perceived effort). Found by comparing every merged function against both
parents and by a call-arity check over the package, and fixed by adopting
upstream's callers together with each helper.

**Tests that could not fail, made able to.** The DXT manifest test compared the
manifest against the generator, which both read one hand-kept module list, so it
passed while omitting this fork's `analytics` and `auth_tools`; a new test pins
that list to `main()`. A new remote contract test first compared the withheld
set against `REMOTE_EXCLUDED_TOOLS` itself, and so passed with the exclusion
emptied; it now asserts a literal.

Tools: stdio 168 → 172, remote 166 → 169. Tests: 783 → 1072.

## Documented what the new Coach tools actually return — 2026-09-19

A review from a parallel session found a behaviour worth knowing and three
claims that outran the evidence. No tool behaviour changed; the documentation
now matches what the endpoints do.

**The finding: the workout feed under-counts a plan week.** An adaptive plan
reserves days before generating workouts for them. `get_garmin_coach_workouts`
returns only generated ones; `get_coach_plan_progress` also returns the reserved
days — a `date` and `completed: false` with no ids, the "Stay Tuned for Details"
entries in Garmin's app. Over 2026-09-13..09-26 that is 7 entries against 5.
This is the only way to see a week's true shape, and nothing said so. Now in the
docstrings of both tools, in `FORK.md`, and pinned by a test.

It falls straight out of the implementation — `completed` is a bool so `False`
survives the strip-`None` pass while the null ids do not — but it was not
anticipated when the tool was written.

**Three claims narrowed:**

- `performanceRating` — the docstring asserted it measures execution against the
  prescription. That was inferred from two identical `GOOD` samples. It now says
  only that it is a per-workout rating from Garmin Coach, with the scale
  explicitly unobserved.
- `performed_at` — confirmed device-local with no zone designator, byte-identical
  to the activity's `start_time_local` and four hours behind `start_time_gmt`.
  Documented, since appending `Z` moves an evening session to the next day.
- `pre_plan_training_pace_seconds` — Garmin sends a bare number, and it stays
  **formally unresolved**. Three earlier notes here have been withdrawn.

  **Only registration-day data counts.** A value captured 2026-09-13T20:09:50Z
  cannot have been computed from a session on the 14th or the 17th. Applying
  that cut removed an argument from *each* side: the per-kilometre reading
  rested on a 09-17 composite, and the per-mile reading rested on the 09-14
  benchmark interval. Measured across the four sessions that did exist —
  09-02, 09-07, 09-09, 09-11:

  | | per session | per interval |
  |---|---|---|
  | run segments | 336.8–397.7 s/km | 308.6–424.5 s/km |
  | walk segments | 710.3–733.1 s/km | |
  | whole activity | 551.1–588.0 s/km | |

  Read as **seconds-per-mile**, 617 is 383.4 s/km — inside both run bands.
  Read as **seconds-per-kilometre** it is 16:33/mile — above every run figure
  by 45% or more and above every composite by 4.9% or more. It matches nothing
  that existed when it was captured. The asymmetry is the argument: landing
  inside a 116-second band does not prove per-mile, but fitting nothing at all
  sinks per-kilometre.

  **A second check, independent of activity data.** The goal is 31:00 over 5K,
  or 372.0 s/km. Against a per-mile baseline that is 3.0% faster — an ordinary
  ten-week target. Against a per-kilometre baseline it is 39.7% faster. Garmin
  publishes `confidence` 78 for that pairing, and the number is Garmin's own,
  computed from baseline and goal together. No coaching system rates a 40%
  improvement in ten weeks at 78. Because this reads two fields of one payload,
  no stale or misdated snapshot can spoil it.

  **Provenance is open, and a note claiming otherwise was wrong.** It argued
  these fields must be self-reported because `pre_plan_weekly_mileage` is 0
  while the account had logged runs — "no derivation rounds that to zero". The
  zero was entered at registration, so it says nothing about Garmin's method.
  Nothing was entered for pace, which leaves **defaulted or derived**. Derived favours per-mile, per
  the bands above; a default favours per-mile too, since 10:17/mi is a
  plausible beginner default and 16:33/mi is not a pace anyone would be
  defaulted to. Both surviving branches point the same way.

  It stays unresolved because no branch is directly observed — **not** because
  the readings are balanced. They are not, and nothing currently argues for
  per-kilometre. If the setup flow did ask for pace and he simply does not
  recall, "entered" returns and the derived argument weakens. Flipping display
  units will not settle it: a registration-captured value does not change with
  display preference.

**And one question answered:** `protected` (workout feed) and `benchmark` (ATP
calendar) are different fields from different services — neither sends the
other's key. They coincided on the one benchmark observed, which is not evidence
they are the same flag.

Tests: +2. Result: 783 passed.

## Three tools from captured traffic — 2026-09-19

Built from a second HAR of Garmin Connect's own web client, this time with the
plan detail page open. Every fixture in the tests is a real response body.

**`get_coach_plan_progress`** — the significant one.
`/atp-api/atp/athlete/calendar` returns a **`performanceRating`** for each
completed workout: Garmin Coach's own assessment of how the session was executed
against what it prescribed. Both of this account's completed sessions came back
`GOOD` / "Good Job".

That rating is not the watch's training effect, which measures physiological
load. It is adherence to the prescription, and it exists nowhere else in this
server — not in the GraphQL workout feed, not in the activity summary. The same
endpoint also flags `benchmark` workouts, the plan's own checkpoints, and
carries the `activityId` link, so one call covers prescribed, performed and
graded over any date range.

**`get_coach_plans`** — properly replaces the `get_training_plans` deleted this
morning. `/atp-api/atp/athlete/active` and `/completed` return full plan objects,
so a plan id can be discovered without first fetching a week of workouts.
Completed plans are labelled and can be skipped.

**`get_sensors`** — `/device-service/sensors` carries battery level, last
connection and firmware for paired straps and pods. `get_devices` returns names,
models and serials but no battery state, which is the thing worth checking before
a session. Garmin lists the same sensor once per paired device, so entries are
de-duplicated by serial.

**Not built**, having seen their payloads: `atp/athlete/feed` (a timeline whose
tips are Contentful ids needing a second lookup to become readable, and whose
graded entries duplicate the calendar), `atp/athlete/nextWorkout` (subsumed by
the calendar), `atp/types` and `atp/setup/plans/change` (browse-once data for
choosing a plan, not for carrying in every session).

Tests: +12, all fixtures captured rather than invented. Result: 781 passed.
Tool counts stdio 168 / remote 166.

## get_coach_plan_details — the plan endpoint that actually works — 2026-09-19

Captured Garmin Connect's own network traffic to find what the web client calls,
rather than guessing at endpoints again. Three things came out of it.

**The removal was right, now proven from the browser.**
`GET /gc-api/trainingplan-service/trainingplan/plans?limit=50` returns
`{"trainingPlanList": []}` from a fully authenticated browser session with the
plan active. That service lists structured/phased plans; it does not know about
adaptive ones. The tool deleted this morning was calling a working endpoint that
simply has nothing to say about Garmin Coach.

**The real endpoint is on a different service prefix.**
`GET /atp-api/atp/athlete/plan?lang=en&athletePlanId=<id>` — `atp-api`, not
`gc-api/trainingplan-service`. That is why the old tool 404'd: right concept,
wrong service. `connectapi()` reaches it unchanged, verified against the live
plan. New tool `get_coach_plan_details` returns what the workout feed does not:

```
goal_time (31:00) and goal_type      confidence (Garmin's own 0-100 estimate
workout_days, long_run_day            that the goal will be met, which moves
coach_key, race_event_id              as you train)
pre_plan_weekly_mileage / pace        paused / quit
```

**The plan name was never a field.** The web client assembles "5K Plan with
Coach Jeff" client-side from the race distance and a second GraphQL endpoint —
`POST /gateway/graph-atp/graphql`, distinct from the `trainingPlanScalar` one
this fork uses — which resolves `coachKey: "JeffGalloway"` to a first and last
name. Earlier sessions spent effort looking for a `planName` that does not exist
server-side.

`userPk` is deliberately not exposed, as with `ownerId` earlier today: account
identifiers with no analytical value. Tests assert both stay out.

The fixture is the captured payload verbatim, and a test asserts the tool calls
`atp-api` and *not* `trainingplan-service` — pointing it back at the dead service
would reproduce exactly the bug that got three tools deleted.

Tests: +6. Result: 769 passed. Tool counts stdio 165 / remote 163.

## Coach workout curation: plan linkage, and prescribed vs performed — 2026-09-19

A second audit, one level below the plan-level fix earlier today. It found much
less, which is the useful result: at the workout level the curation was already
reading the right key names.

**`workoutPhrase` is not a bug.** The workout's training intent
(`AEROBIC_BASE`, `ANAEROBIC_SPEED`) is read correctly — Garmin simply leaves it
null on an ATP plan, along with `estimatedDurationInSecs`,
`estimatedDistanceInMeters`, `tpPlanName`, `tpType` and `workoutUuid`. Nothing
to fix; the data is not sent.

**One real gap.** Garmin carries the plan id in a different field per plan
family — `atpPlanId`, `itpPlanId`, `fbtAdaptivePlanId`, `selfGuidedPlanId`. The
curation read two of them, and neither is the one an adaptive plan uses, so
`training_plan_id` was null on every workout of a Coach plan. Now falls back
across all four.

**Two fields added:**

- **`performed_at`** (`associatedActivityDateTime`) — when the workout was
  actually done, against `scheduleDate` for when the plan asked for it. The gap
  between the two is what adherence over a twelve-week plan is made of, and it
  was not previously visible.
- **`protected`** — Garmin will not reshuffle a protected workout when the plan
  adapts, so it marks a fixed point (a benchmark, or the race). Emitted only
  when true; most workouts are unprotected.

**Deliberately not exposed:** `ownerId`, an account identifier with no
analytical value, asserted absent by a test.

The fixture in `test_coach_plan_curation.py` is now the live payload verbatim —
two real workouts, one completed and protected, one upcoming — so the nulls that
make this fragile are pinned alongside the values.

Tests: +4. Result: 763 passed.

## Upstream sync 2026-09-19 — 3 commits, 1 new tool

**`get_energy_balance`** — derives a composition-based TDEE from logged intake,
Garmin's expenditure model, and weight change over a date range. It completes
work taken in the previous sync: `get_stats_range` and
`get_nutrition_summary_between_dates` supply exactly the two inputs it needs,
so the fork now has the whole chain rather than the raw materials. 426 lines
with 422 lines of tests.

Two docs commits: running multiple Garmin accounts via `GARMINTOKENS`, and a
Windows Smart App Control troubleshooting note.

**The conflict was the documented one**, resolved from `FORK.md`'s recipe rather
than re-derived: upstream inserts the new tool immediately before
`get_user_summary`, whose signature this fork changed to thread `ctx`, so the
boundary collides. Take upstream's block, drop its last line, restore our
signature. Third sync running with this shape; writing it down turned a careful
read into a rote edit.

The documented-count guard fired again, correctly — it caught `CLAUDE.md` and
`FORK.md` after the README had already been updated by hand. Worth noting its
own second-order effect: the test total it reports moves once the count tests
themselves go from failing to passing, so the figure written into `FORK.md` has
to be the post-fix one (759, not the 757 seen while they were red).

Result: 759 passed. Tool counts stdio 164 / remote 162.

## Coach plan tools: three removed, one fixed — 2026-09-19

An enrolled Garmin Coach plan finally existed to test against, and it showed the
three training-plan tools added on 2026-09-02 were broken — exactly the risk
flagged when they shipped, and for exactly the predicted reason.

**Removed.** Built on `trainingplan-service` REST, which does not serve an
enrolled adaptive plan:

- `get_training_plans` → `/plans` returned an **empty list** while plan
  `1789330190` was active. It reported "you have no plans", which is worse than
  no tool: an error is a signal, an empty list is a wrong answer.
- `get_adaptive_training_plan_details` → `.../fbt-adaptive/{id}` returned
  **404** for a plan id taken from the working feed.
- `get_training_plan_details` → same dead family, untested.

**Fixed, and this is where the data actually was.** Upstream's
`_get_garmin_coach_workouts` reads the plan's `trainingPlanDetailsDTO` but picks
only `trainingType` — a key adaptive plans do not have. It resolved to `None`,
the strip-`None` filter dropped it, and the entire DTO went with it. The tool
could return nothing but an id and a classification.

The DTO in fact carries the plan's goal and shape, now surfaced:

```
race_name, race_day, workouts_per_week,
remaining_workouts_this_week, registration_date, plan_completed
```

For this account that is a 5K on 2026-11-26, three sessions a week — the thing
an adaptive plan is *for*, previously discarded on every call.

**Upstream's own test proved the bug.** Its fixture contains
`workoutsPerWeek: 4`, and its assertion expected that field to be absent from
the output. Surfacing the real fields made that assertion fail — upstream was
asserting its own data loss. The expectation was corrected rather than silenced.

`tests/integration/test_coach_plan_curation.py` pins the curation against the
live ATP payload verbatim, including the two facts that make it fragile:
`planName` is `None` for adaptive plans, and there is no `trainingType` key.
Verified non-vacuous by restoring upstream's curation, which fails it on
`KeyError: 'race_name'`.

Tool counts stdio 166 → 163 / remote 164 → 161. Result: 746 passed.

## Availability audit: what is left to pull in — 2026-09-10

Surveyed every source this fork draws from, to answer whether anything remains
worth taking.

- **Both parent forks are fully absorbed.** `Tomas2D/garmin_mcp` (last commit
  2026-06-04) and `coloboxp/garmin_mcp` (2026-05-27) each have **zero** commits
  not in our `main` and **zero** tools we lack — 124 and 122 against our 166.
  Nothing to take, and both look dormant.
- **Upstream is current** — 0 commits behind after today's sync.
- **The library is eight releases behind, and staying there.** We pin
  `garminconnect==0.3.5`; latest is `0.3.13`, which adds 16 methods and removes
  none.

**The pin invariant was understated and is now corrected.** It said the stored
token format "depends on the 0.3.x line", which implies any 0.3.x is safe. It is
not: **0.3.13 drops `garth` entirely**, replacing it with `curl_cffi` +
`ua-generator`. Garth is this fork's whole auth substrate — `garth.dump()` in
`session_manager`, the `OAuth1Token`/`OAuth2Token` handling, the
`di_token`/`di_refresh_token`/`di_client_id` blob the token-import page accepts,
`GarthHTTPError` in `auth_tools`, and the 429 fail-fast client that patches
garth's retry `status_forcelist`. A bump past the last garth-based release is an
authentication-layer rewrite, not a version change, and would likely invalidate
every session already stored on the `/data` volume.

The 16 new methods do not justify that. The appealing ones —
`push_workout_to_device`, `update_workout`, `get_hrv_data_range` — are
conveniences over capabilities this fork already has.

**A note on how this was found.** The first comparison reported `get_spo2_data`
as removed in 0.3.13, which would have been a blocker. It was not removed; the
method list had been filtered through `^[a-z_]+$`, which excludes digits, so
`spo2` was silently dropped from one side and read as a removal. A second filter
in the same investigation (`grep -v "^ "`) ate the indented answer to a different
question. Both produced confident, wrong output rather than an error — the same
shape as the placeholder scanner, the workflow that never ran, and the test that
swallowed every exception.

## Upstream sync 2026-09-10 — 9 commits, 2 new tools

**New tools:** `get_stats_range` (multi-day calorie/step totals, 28-day cap) and
`get_nutrition_summary_between_dates` (multi-day intake totals, 61-day cap).
Both replace "call the single-day tool once per day" loops.

**Fixes taken:** nightly HRV and period averages now populate; a night with null
sleep-phase breakdowns no longer crashes; nutrition goals read `calorieGoal` and
nested `macroGoals` rather than the old flat fields, and verify the write;
progress-summary calorie units corrected with misleading fields dropped; strength
workouts compare exercises by index for the rest-step skip; Garmin exception
translation keeps the original message; `endConditionZone` documented.

**The documented-count guard fired on its first sync**, which is what it was
added for. Four tests failed the moment the merge landed — `CLAUDE.md`,
`FORK.md`, and both README count claims — because the tool total moved 164 → 166
and nothing in the merge updates prose. Previously that drift was silent and
accumulated for months; here it was a red suite before the branch was pushed.

**Conflicts (3), all the same shape as the last sync:** upstream inserts a new
tool immediately before an existing one whose signature this fork changed to
thread `ctx`, so the boundary collides. Took upstream's new tool and restored our
signature in each case. The one exception was the nutrition settings writer,
where upstream's version is a genuine fix and was taken whole; its two
`garmin_client.` calls were normalised to the `client` the function had already
resolved, since mixing both in one body reads as though they differ.

No new path-shaped parameters, so the remote-mode tripwire stayed quiet.

Having hit the same conflict shape twice running, `FORK.md` now records it with
the mechanical resolution, and adds the tool modules to its conflict-prone list —
the list previously named only infrastructure files, while both recent syncs
actually collided in `health_wellness.py`, `nutrition.py` and `courses.py`.

Result: 746 passed. Tool counts stdio 166 / remote 164.

## Live-auth tests are provably excluded from CI — 2026-09-02

Two CodeQL alerts were dismissed on the grounds that the tests involved never run
in CI. That was true, but rested on a marker no check enforced — and a dismissal
is sticky: remove the marker, the test runs, live data reaches this public
repository's build logs, and the alert stays closed with nothing to say so.

`tests/unit/test_live_auth_is_excluded_from_ci.py` closes that gap. It detects
any test module performing a real Garmin login (matching on the calls, with
comments stripped, so new files are covered and a prose mention in
`test_session_manager.py` is not a false positive), asserts each is marked
`e2e`, and separately runs the real collection command to confirm the CI
selection picks up none of them.

**Writing it immediately found a second module.** `tests/test_mcp_debug.py` was
unmarked and therefore *did* run in CI. It performs a real `client.login()` and
printed the login email — `print(f"Logging in with email: {email}")` — while
catching every exception, so it passed regardless of what happened. Today that
prints `None`, because CI holds no Garmin credentials; the moment `GARMIN_EMAIL`
were added to CI it would print a real address into public logs. Now marked
`e2e`, and the print reports presence rather than the value.

Verified the guard fires: commenting out the marker on `test_garmin.py` fails the
suite by name.

Tests: +7. Result: 718 passed.

## CodeQL first scan: workflow permissions hardened — 2026-09-02

I predicted CodeQL would find nothing. It found 8; six were real.

**Fixed: `GITHUB_TOKEN` was unconstrained in all three workflows.** None declared
`permissions:`, so the token inherited the repository default, which can be
read/write. All three now pin `contents: read` at the top level. These jobs only
read the repository — they never push, comment, or publish — so a broader token
was blast radius for no benefit: a compromised dependency pulled during
`uv sync` would have been running with push rights against a repository whose
`main` is otherwise protected.

**Two dismissed as false positives in context**, reasoning recorded in
`OPERATIONS.md` so they are not re-litigated:

- `tests/test_garmin.py` printing a resting heart rate. The module sets
  `pytestmark = pytest.mark.e2e` and CI runs `-m "not e2e"`, so it never
  executes in CI and no health data reaches this public repository's build logs.
  Worth checking rather than assuming, given the repo is public — and worth
  knowing that removing that marker would make it a genuine finding.
- `courses.py` writing a GPX to disk. The write is stdio-only; remote mode
  refuses `output_path` and returns the file inline, so it is the user's own
  route on their own machine.

## Documented counts are now test-enforced, plus a security policy — 2026-09-02

The documentation audit earlier today fixed four stale counts. This fixes the
*cause*: nothing failed when a count was wrong, so drift was only ever found by
someone recounting by hand.

- **`tests/unit/test_documented_counts.py`** derives the tool counts by
  registering every module, then fails when `CLAUDE.md`, `FORK.md`, or
  `README.md` disagrees — including the README's per-section list, which is
  where the drift actually accumulated (148 against 164 registered). Verified
  non-vacuous by reintroducing both real drifts and confirming each is caught:
  the section failure prints every section and its count, so the wrong one is
  immediately visible.
- **`SECURITY.md`** — private vulnerability reporting has been enabled for a
  while, but nothing on the repo said so, which made the channel undiscoverable.
  States the reporting route, sets honest expectations (a personal fork, best
  effort, no bounty), scopes what is worth reporting given the server holds
  Garmin tokens, and notes that upstream bugs should also go upstream since this
  fork cannot fix them for upstream's users.

Tests: +4. Result: 711 passed.

## Documentation audit — 2026-09-02

Checked every count and claim in the docs against the running code. Most were
right; these were not.

- **`CLAUDE.md` still said stdio 150 / remote 148.** This is the file loaded
  automatically at the start of every session, so its stale figure was the first
  thing any future session would read — and the check it prescribes ("re-enumerate
  tool counts") would have been measured against a wrong target. Now 164 / 162.
- **`README.md` per-section tool counts summed to 148, not 164.** Drift
  accumulated across several syncs: Nutrition was six under, Workouts six under,
  Data Management (3 tools) was never listed at all, and Gear Management was two
  *over* — an error introduced earlier the same day by assuming
  `get_activity_gear` lived in `gear_management` when it is in
  `activity_management`. Every section recounted from the registered tools; the
  sections now sum to exactly 164.
- **`OPERATIONS.md` listed CodeQL as deliberately off.** It was enabled today.
  Moved to the "on" list with what it actually scans (Python *and* GitHub
  Actions — relevant now that Dependabot opens PRs modifying workflow files) and
  its three non-gating check runs.
- **`README.md` skip rationale for `get_activity_details` sharpened** — the real
  reason is not payload size but that `get_activity_fit_data` parses the true FIT
  file at per-second resolution, where that endpoint returns ~2000 downsampled
  chart points.

## Training-plan discovery and per-gear activity lists — 2026-09-02

Four tools filling gaps found by auditing this fork's coverage of the
`garminconnect` library (134 public methods; 29 were unused).

- **`get_training_plans`**, **`get_training_plan_details`**,
  **`get_adaptive_training_plan_details`** — the fork could already read the
  workouts *inside* a plan (`get_garmin_coach_workouts`) but could not list or
  inspect the plans themselves. Adaptive (Garmin Coach) plans are served by a
  separate endpoint, so they get their own tool; `get_training_plans` reports
  which family each plan belongs to, and Garmin spells that flag two different
  ways across families.
- **`get_gear_activities`** — the reverse of `get_activity_gear`. `get_gear`
  reports a shoe's or bike's accumulated total and `get_activity_gear` answers
  "what did I wear on this run", but nothing itemised the activities behind a
  total. That is what makes a mis-recorded activity findable: a GPS dropout
  logging 0.49 mi for a 1.78 mi walk silently undercounts a shoe by 1.3 mi, and
  the only way to spot it was fetching every activity and checking its gear one
  at a time. The tool sums distance itself so the figure can be reconciled
  against what `get_gear` reports.

**Deliberately not built**, having compared them against existing coverage:

- `get_activity_details` — Garmin's downsampled chart feed (2000 points). Our
  `get_activity_fit_data` parses the real FIT file at full per-second
  resolution and derives what that endpoint never exposes. It would be a
  lower-fidelity duplicate; the README already listed it as skipped.
- Golf (3 methods) — not used.
- `set_gear_default`, badges, `delete_blood_pressure`,
  `set_activity_exercise_sets` — one-time settings or cosmetic. Every tool is
  description text the model carries in every session, so unused ones make the
  used ones harder to find.

Tests: +7. Result: 707 passed. Tool counts stdio 164 / remote 162.

## Dependabot manages GitHub Actions versions — 2026-09-02

GitHub is deprecating Node 20; `actions/checkout@v4` and `astral-sh/setup-uv@v5`
are being force-run on Node 24. Nothing is broken yet, but the fix by hand is ten
`uses:` pins across three workflows, and it recurs at every runtime deprecation.

`.github/dependabot.yml` now enables version updates for the **`github-actions`
ecosystem only** — monthly, grouped into one PR. This is an exception to the
"version updates off" decision, not a reversal of it: that decision is about
`pip`, where the deliberate pins (`garminconnect==0.3.5`, `mcp<2`, exact
`requests` / `python-dotenv`) would generate PRs to close forever. The actions
ecosystem holds no such pins, so there is nothing for Dependabot to fight, and
its PRs still have to clear all four required checks.

Also fixes a grouping error introduced in the same edit to `OPERATIONS.md`, which
briefly listed CodeQL and automatic dependency submission under "deliberately
on". Both are off.

## Upstream sync 2026-09-02 — 17 commits, 10 new tools

First sync since the stdio/remote split was collapsed, and **the first that
needed no tool migration at all**: upstream's 10 new tools use the bare
`garmin_client` global and worked unchanged through `_ResolvingGarminProxy`.
Verified with a real one — `get_calendar_events` — that two callers dispatch to
their own clients (one call each, no bleed), not just with the simulated tool in
the contract test.

**New tools:** `get_acclimation`, `get_running_tolerance(_trend)`,
`get_heart_rate_zones` / `set_heart_rate_zones`, `get_course_details`,
`download_course_gpx`, `get_calendar_events` (new `calendar_events` module),
`get_sleep_summary_range`, `get_activity_fit_messages`.

**Fixes taken:** bounded Garmin call duration so a stalled request can't hang the
server, non-blocking background login, null-section hardening across HRV / sleep
/ progress / body-battery / scheduled workouts, null device-map entries in
`get_training_status`, lactate-threshold unit conversion, VO2-max trend
continuity, strength-workout repeat groups, nutrition query params.

**The tripwire earned itself on its first run.** `download_course_gpx` arrived
with an `output_path` that wrote to the server's disk, and the path-guard test
failed the merge by name. It now returns the GPX inline in remote mode and
refuses the path. Without the guard added hours earlier this would have merged
green, because collapsing the split had just removed the crash that used to stop
it by accident.

**Two things found while merging:**

- **A blind spot in the contract test.** It compared `remote.py`'s configured and
  registered module lists *against each other*, so a module upstream added to
  `__init__.py` alone passed — both of remote's lists were consistently missing
  it. `calendar_events` reached stdio only, and remote would have been short one
  tool. Fixed, and the test now compares the two servers rather than one server
  against itself.
- **Malformed XML in the new GPX writer.** Course and waypoint names were
  interpolated into the document raw, so a name containing `&` or `<` produced a
  corrupt file. Escaped, with a test that parses the output.

Conflicts resolved in `__init__.py`, `courses.py`, `health_wellness.py`,
`nutrition.py`, `training.py`, `workouts.py`. The one that mattered: upstream's
background login replaced the block where we call `set_global_client`, which
stdio's `get_client()` falls back to — taking upstream's version wholesale would
have left every stdio tool unable to resolve a client.

Result: 700 passed. Tool counts stdio 160 / remote 158.

## Collapse the stdio/remote split — 2026-09-02

Every upstream merge used to carry a manual migration: upstream is stdio-only,
so its tools call the module-global `garmin_client`, which was `None` in our
remote mode. Each sync meant grepping for `garmin_client.` and rewriting every
new tool to `get_client(ctx)`; a missed one crashed at runtime for real users.
The pending sync has 10 such tools, the largest batch yet.

**Root cause: `ctx` was a fake dependency.** `get_client(ctx)` only used `ctx`
as a truthiness gate — the caller's identity actually comes from
`get_access_token()`, a per-request contextvar. Every tool carried a `ctx`
parameter solely to satisfy a check that never read it.

- **Dropped the gate**, so a client can be resolved without threading `ctx`.
- **Added `_ResolvingGarminProxy`**, and `remote.py` now `configure()`s all 16
  modules with it. It holds no client: each attribute access resolves the
  *calling user's* client, so two concurrent users never share one, and a tool
  written the way upstream writes them works unchanged in both modes.
- **Fail-closed preserved.** With no token in context, resolution falls through
  to the stdio global — which `remote.py` never sets — and raises.

**The catch, and the reason this shipped with guards.** A tool using the bare
global previously *crashed* in remote mode, and that crash was accidental
protection: it is the only reason upstream's `download_course_gpx(output_path=)`
could not write to our server's disk. Removing the crash would have silently
enabled it. So the same change closes the live hole and replaces the accident
with a test:

- `download_activity_file` now returns the file inline as base64 in remote mode
  and refuses `output_dir`; `set_fit_download_dir` is refused outright (it wrote
  a process-global setting — one caller could redirect every other user's
  downloads). Both were unguarded arbitrary-file-write primitives, the write-side
  mirror of the M3 read primitive fixed in `courses.py`.
- `tests/unit/test_remote_mode_contract.py` fails when any registered tool
  exposes a path-shaped parameter not on a reviewed allowlist, and when a
  registered module is left unconfigured. Verified the tripwire catches
  `output_path` — the parameter on upstream's incoming tool.

Tests: +12, including one that registers an upstream-style tool (bare global, no
`ctx`) and proves it resolves per user. Result: 604 passed. Tool counts
unchanged at stdio 150 / remote 148.

## CI actually scans for vulnerabilities now — 2026-08-21

`security.yml`'s "Check for dependency vulnerabilities" step was a placeholder:
it ran `uv pip list`, echoed *"Checking for known security vulnerabilities…"*,
and checked nothing. Between the job name (`dependency-check`), the step name,
and the reassuring output, it read as a working scanner — the most misleading
possible state, and worse once `OPERATIONS.md` described the surrounding posture.

- **Runs `pip-audit` for real**, against `uv export --frozen --no-dev` — the same
  export `Dockerfile.remote` installs from, so it audits exactly what is deployed
  rather than a fresh resolve. Verified it detects genuine advisories and exits
  non-zero, rather than trusting a clean result from an unproven scanner.
- **Deliberately overlaps Dependabot.** They fail differently: Dependabot is
  asynchronous and graph-derived, pip-audit is synchronous and reports on the PR
  that introduces the problem. Recorded in `OPERATIONS.md`.
- **Left out of the required checks, deliberately** — a newly published advisory
  with no available fix would otherwise block every unrelated PR.
- **Dead lock-file guard fixed.** GitHub runs `run:` blocks under `bash -e`, so
  `uv lock --check` failing aborted the step before its `if [ $? -ne 0 ]` branch
  could run — the "run `uv lock` locally" message had never printed. The step
  failed correctly; the guidance was unreachable. Also moved ahead of the audit,
  since auditing a stale lock file scans the wrong dependency set.
- **`OPERATIONS.md` correction** — it claimed a lock-check failure blocks the
  merge. It does not: `security.yml`'s jobs are not required checks.
- **The workflow has never actually run.** Found while verifying the fix: GitHub
  disables workflows carrying a `schedule:` trigger in forked repositories, and
  disables the *entire* workflow rather than just the scheduled run.
  `security.yml` is the only one of the three with a `schedule:`, so it alone
  sits in state `disabled_fork` — zero runs across the repository's history,
  while `ci.yml` and `pr-validation.yml` ran normally. The failure is silent: no
  run, no error, and PR checks look complete because the other workflows
  reported. Needs a one-click enable in the Actions tab (documented, with a
  verification command, in `OPERATIONS.md`); no repo change can fix it.

## Platform configuration documented — 2026-08-21

No code change. The repository and deployment settings that protect this fork
lived only in one person's memory; `OPERATIONS.md` now records them as the
counterpart to `FORK.md` — code invariants there, platform configuration here.

- **Branch ruleset on `main`** — active, empty bypass list, no direct pushes, no
  force pushes, no deletion, and the four CI checks required with GitHub Actions
  pinned as their reporting source. This changes `FORK.md`'s invariants from
  *visible when broken* to *unmergeable when broken*.
- **GitHub Advanced Security** — secret scanning with push protection, dependency
  graph (off by default on forks), Dependabot alerts / malware alerts / security
  updates / grouped updates, private vulnerability reporting.
- **Dependabot version updates deliberately left off**, with the reasoning
  recorded: the deliberate pins (`garminconnect==0.3.5`, `mcp<2`, exact `requests`
  and `python-dotenv`) would generate PRs that must be closed every time.
- **Railway** — builder pin, `/data` volume, environment-variable contract (names
  and which are fail-closed), and the backup policy: daily schedule plus a locked
  snapshot as a permanent known-good baseline.
- **`FORK.md`** — sync procedure corrected: it told you to merge to `main` and
  push, which the ruleset now refuses. It routes through a PR instead.

## Hardening round 2 — 2026-08-21

Two issues introduced by the same day's fixes, found in follow-up validation.
Filed as "cosmetic"; the first is not.

- **Log injection through `X-Forwarded-For`** — the same bug class as L4, reached
  through a different input. `_client_ip()` reads an attacker-controlled header and
  its value was logged raw at the `/import-token` rate-limit warning, so CR/LF in
  the header could forge log lines. Fixed **at the source**: `_client_ip()` now
  escapes and length-bounds what it returns, so every caller — present and future —
  is safe rather than each log site needing to remember. A sweep found and fixed a
  third site as well (raw request `state` in the auth-state warnings).
- **Unsanitised `course_name` as a multipart filename** — introduced with the M3
  fix. Now passed through `_safe_upload_filename()`: strips directory components
  (`../../etc/passwd` -> `passwd.gpx`), quotes that could inject into
  `Content-Disposition`, and CR/LF; falls back to `course.gpx` when nothing usable
  remains, and bounds the length.

Tests: +4. Result: full suite 592 passed.

## Dependency refresh — 2026-08-21

Full `uv lock --upgrade` of everything the deliberate pins allow (~30 packages),
plus removal of four transitive packages nothing needs any more (`rich`,
`markdown-it-py`, `mdurl`, `sniffio`).

**The invariant pins held automatically**, which was the point of recording them:
`garminconnect` stayed `0.3.5`, `garth` stayed `<0.6.0`, `requests` and
`python-dotenv` unchanged, and **`mcp` stopped at 1.29.0 rather than 2.x** — the
`<2` cap prevented an upgrade that would have swapped out `mcp.server.fastmcp`
and broken the server outright.

Notable moves, all in the serving path and therefore validated explicitly:
`starlette` 1.3.1 -> 1.6.0, `sse-starlette` 2.2.1 -> **3.4.8** (major),
`uvicorn` 0.34.0 -> 0.52.4, `pydantic` 2.12.5 -> 2.13.4 (+ `pydantic-settings`
2.8.1 -> 2.15.0), `curl-cffi` 0.15 -> 0.16 (garth's HTTP layer), `click` 8.1.8 ->
8.4.2 (clears the advisory; `click.edit` was never called here).

Verification beyond the suite: the OAuth layer imports and its RFC 9728 patches
apply; the remote app builds and wraps in the security-headers middleware; and the
server was started locally on the new stack, where `/mcp` returned 401 both
anonymously and with a forged bearer, discovery served 200, and all five security
headers were present.

Known benign warning: `pydantic-settings` 2.15 emits
`IncompleteFieldDefinitionWarning` for MCP's own `FastMCP.lifespan` field (an
unresolved forward reference in the SDK's settings model, not our code, and a
field this server never sets).

Result: full suite 588 passed.

## Security review backlog — M3, L1, L2, L3, L4

Closes the findings deliberately deferred from the August 2026 review.

- **M3 — remote tools accepted server filesystem paths.** `upload_course` read
  `gpx_path` off the server's disk in remote mode: an arbitrary-file-read
  primitive (any `.gpx`-suffixed file) for any authenticated user. It now takes
  `gpx_base64` and refuses `gpx_path` in remote mode, where a server path is both
  useless to the caller and dangerous. Local stdio use is unchanged.
- **L1 — analytics saved-report store was global.** Scoped per `user_id` in
  remote mode, so one user can no longer read, overwrite, or delete another's
  report definitions.
- **L3 — login-limiter lockout and allowlist oracle.** The limiter is keyed on
  email + client IP (email alone let anyone lock an allowlisted account out with
  one request every ~37s), and the browser login path now returns a single
  generic error for both "not allowlisted" and "bad credentials" so membership
  cannot be inferred by differencing. The specific reason is still logged.
- **L2 — container ran as root.** The image now starts as root only long enough
  to take ownership of the volume, then drops to an unprivileged `appuser` via
  `gosu` before exec'ing the server, so an RCE in the Python process does not get
  root in the container. A bare `USER` directive cannot work here: Railway mounts
  volumes root-owned at container start, and its documented workaround
  (`RAILWAY_RUN_UID=0`) would force root again.
- **L4 — log injection.** Untrusted values are escaped before logging
  (`_safe_log`), so CR/LF in an email cannot forge log lines.

Tests: +10 covering each behaviour, including that the two login rejections are
byte-identical and that an attacker cannot lock out the real user from another IP.

## Security review fixes — 2026-08-20

From the August 2026 security review (findings H1, M1, M2):

- **H1 — CVE-2026-54447** (`garminconnect` <=0.3.4 writes `garmin_tokens.json`
  world-readable): pin raised to `garminconnect==0.3.5`, and
  `session_manager` now calls `secure_token_dir()` after **every** token dump so
  remote mode gets owner-only permissions regardless of library version.
  Verified: 0.3.5 writes mode `0o600`, and the di-token format
  (`di_token`/`di_refresh_token`/`di_client_id`) round-trips unchanged, so the
  pin invariant's re-verification requirement is satisfied.
- **H1 residual closed** — `SessionManager` now sweeps existing session
  directories at startup and applies owner-only permissions, so token files
  written *before* the hardening (mode 0644 on the volume) are healed in place.
  No manual chmod or re-import needed; idempotent and logged.
- **M1 — rate-limit bypass via spoofable `X-Forwarded-For`**: `_client_ip()` now
  keys on the LAST XFF hop (appended by the edge proxy) instead of the first
  (client-supplied). Previously an attacker could mint a fresh bucket per
  request and bypass the `/import-token` limiter. Recorded as an invariant, with
  a regression test proving the old logic yields 30 buckets over 30 requests
  where the fix yields 1.
- **M2 — h11 CVE-2025-43859** (request smuggling): `h11` 0.14.0 -> 0.16.0
  (httpcore 1.0.9) in the regenerated lockfile.
- Python floor raised to >=3.12 (required by garminconnect 0.3.5); CI matrix
  trimmed to 3.12/3.13 and the DXT manifest/bundle updated to match.

Deferred (documented in the review report, not scheduled): M3 remote
`upload_course` server-path read, L1-L4 (shared analytics report store, non-root
container, login-limiter lockout, log injection).

Result: full suite 576 passed; tool counts stdio 150 / remote 148.

## Security hardening — 2026-06-18

Phase-1 self-review of the auth surface (`oauth_provider.py`) and its fixes:
- **Reflected XSS fixed** — HTML-escape `state` and `error` on the login and MFA
  pages, which reflected the raw `?state=` query param into the credential form.
- **Rate limiting added** — `/login` (per email), MFA callback (per pending state),
  and `/import-token` (per IP). Slows credential-stuffing / MFA brute-force and
  avoids re-hammering Garmin SSO.
- **Tokens hashed at rest** — access/refresh tokens stored as SHA-256; lookups hash
  the incoming token. A one-time, idempotent migration hashes any pre-existing
  plaintext rows, so live sessions are **not** disrupted on deploy.
- **Security response headers** (Phase-2 finding) — a pure-ASGI middleware adds
  HSTS, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, a strict CSP
  (`default-src 'none'` — blocks scripts), and `Referrer-Policy: no-referrer` to
  every response. Verified live: Phase-2 probe was 10/10 pass with only these
  headers flagged; now added.

Review confirmed clean: parameterized SQL (no injection), constant-time secret
compare, single-use auth codes, per-user isolation, no eval/pickle/path-traversal.
Full suite: 464 passed.

## Upstream sync — 2026-06-20

Merged `Taxuspt/garmin_mcp` (12 commits, PRs #219–#243).

**Taken from upstream:**
- **`mcp` capped `<2`** (#227) — mcp 2.x renames `mcp.server.fastmcp` →
  `mcp.server.mcpserver` (`FastMCP` → `MCPServer`). Without the cap a fresh
  dependency resolve could pull 2.x and break the server. Recorded as an invariant.
- New tools: `search_foods` (catalog search + source routing for `log_custom_food`),
  `get_garmin_coach_workouts` (with `get_training_plan_workouts` as a compat alias).
- Fixes: weather temperature conversion + wind label (#223); nested workout target
  bounds moved to step level (#221); invalid category on strength steps (#222);
  custom bpm HR range in `create_run_workout` (#224); virtual challenge field
  mapping (#212); DXT `${HOME}` token path (#204); VO2 max profile fallback (#240).
- Dependency: `cryptography` 48.0.1 → 50.0.0 (validated). Hatch wheel packaging.

**Reconciled (remote multi-user):**
- Migrated every new/rewritten path to `get_client(ctx)`: `search_foods`, the
  Garmin Coach helper (now takes the resolved client), and upstream's rewritten
  VO2 trend loop (`_get_max_metrics_range` + profile fallback). None leak `ctx`.
- `token_utils`: kept our path helpers **and** upstream's `resolve_token_path`.
- `training.py`: kept our client-passing `_get_activity_type_mapping` alongside
  upstream's new VO2 helpers.

Result: full suite 573 passed; tool counts stdio 150 / remote 148.

## Upstream sync — 2026-06-19

Merged `Taxuspt/garmin_mcp` (PRs #201 batch, #205/#206, #163/#165).

**Taken from upstream:**
- New tools: `set_nutrition_daily_settings`, `get_training_load_balance`.
- Fixes: weather °C/°F label for imperial accounts; suppress stdout during login
  to prevent MCP stdio corruption; `token_utils.secure_token_dir()` (owner-only perms).
- **Dependency bump: `mcp` 1.26.0 → 1.28.1** (validated against the OAuth provider,
  RFC 9728 patches, and security-headers middleware). `garminconnect` stays `0.3.2`.

**Reconciled (remote multi-user):**
- Migrated the new tools + the weather fix's `get_unit_system()` call to
  `get_client(ctx)`. None leak `ctx`.
- Adapted upstream's new courses tests to our pattern (`set_global_client` fixture;
  mock the top-level `Garmin.connectapi` error-handling wrapper).

Result: full suite 484 passed; tool counts stdio 148 / remote 146.

## Upstream sync — 2026-06-18

Merged `Taxuspt/garmin_mcp` (PRs #147–#162, Issues #128/#155).

**Taken from upstream:**
- New tools: `set_activity_type`, `set_activity_description`, `set_activity_event_type`,
  `set_perceived_effort`, `set_activity_feel`, `delete_custom_food`, `create_run_workout`;
  `delete_food_log` reworked (UUID + `meal_date`); custom-food brand/micros fields;
  cycling VO2 max in training status; `get_activity` surfaces description/event type.
- Fixes: `power.between` cycling target-type (#155); nutrition write-tool crashes;
  Windows stdio newline handling (#128).

**Reconciled (remote multi-user):**
- Migrated every new tool off the stdio-only `garmin_client` global to
  `get_client(ctx)`, and threaded the client through the `_put_activity_update` /
  `_update_activity_summary` helpers. None leak `ctx`.
- Kept upstream's nutrition fixes (UUID-aware delete, dict-shaped customFood
  responses) with our `get_client(ctx)` calls.
- Migrated `training.py`'s `_get_activity_type_mapping` helper off the module
  global too — the codebase now has **zero** module-global client usages, so every
  tool is remote-safe (activity-type names no longer degrade to "unknown" in
  remote mode).

Result: full suite 451 passed; tool counts stdio 146 / remote 144.

## Upstream sync — 2026-06-17

Merged `Taxuspt/garmin_mcp` (upstream PRs #140/#141/#142, Issues #137/#138/#139).

**Taken from upstream:**
- Security: workout target-type/end-condition validation; date + GPX-path
  injection validation.
- New tools (now `get_client(ctx)`-migrated so they work in remote mode):
  `create_manual_activity`, `download_activity_file`, `set_fit_download_dir`,
  `unschedule_workout`, `unschedule_workouts`.
- `_GarminProxy` (friendly runtime error messages); `GARMIN_MCP_TRANSPORT`
  plumbing (stdio default) + `/healthz`; dependency bumps (starlette 0.52→1.3.1,
  pyjwt, cryptography, python-multipart). `garminconnect` stays `0.3.2`.

**Reconciled / not taken:**
- Kept our per-user `get_client(ctx)` pattern, no-token startup, and stdio-only
  `auth_tools`. Migrated upstream's new tools off the module global.
- Did **not** adopt PR #141's unauthenticated HTTP transport as the public
  server — our OAuth2 remote (allowlist + import-secret + per-user sessions) stands.

Result: full suite 421 passed; tool counts stdio 139 / remote 137.

## Fork divergence

### Added
- **Historical analytics — 8 tools** (`src/garmin_mcp/analytics.py`): rolling
  baselines, wellness anomalies, lagged correlations, weekly review, and
  saved/custom multi-metric health reports. Registered in `remote.py` and
  `__init__.py`. _Adapted from coloboxp/garmin_mcp PR #121._ (PR #1)
- **Interactive auth — 2 tools** (`src/garmin_mcp/auth_tools.py`):
  `check_garmin_auth`, `login_to_garmin`; stdio-only (`__init__.py`).
  _Adapted from PR #121; token dump migrated to `garmin.client.*` for garminconnect 0.3.2._ (PR #1)
- **`token_utils` helpers**: `resolve_path`, `ensure_token_directory`,
  `without_token_env`, `_clean_config_value` (additive). (PR #1)
- **Token import** for the remote server: paste a pre-minted token on the login
  page, or `POST /import-token`. Lets a token minted on a residential IP be used
  by the server, bypassing Garmin's datacenter-IP throttling. (PR #3, #4)
- **Railway deploy config**: `railway.json` pinned to `Dockerfile.remote`. (PR #1)

### Security
- **Email allowlist** (`GARMIN_ALLOWED_EMAILS`) enforced in
  `oauth_provider.handle_login_callback`; fail-closed (unset rejects all). (PR #1)
- **Import-secret gating** (`GARMIN_IMPORT_SECRET`): required, with constant-time
  compare, on both token-import paths in addition to the allowlist; fail-closed
  (unset disables import). Closes a session-overwrite (DoS) vector on the
  browser import path. (PR #4, #5)
- **Reflected-XSS fix**: HTML-escape `state`/`error` on the login & MFA pages. (PR #9)
- **Rate limiting** on `/login`, MFA callback, and `/import-token` (`_RateLimiter`). (PR #9)
- **Token-at-rest hashing**: access/refresh tokens stored as SHA-256, with an
  idempotent migration for existing rows. (PR #9)
- **Response security headers** (HSTS, nosniff, X-Frame-Options, CSP,
  Referrer-Policy) via `_SecurityHeadersMiddleware`. (PR #10)

### Fixed
- **429 fail-fast login client** (`oauth_provider._new_login_client`): excludes
  429 from garth's retry list so a rate-limited Garmin login isn't amplified into
  a retry storm. (PR #2)

### Deployment / portability
- **`$PORT` support**: `config.port` honors the platform-injected `PORT`
  (then `GARMIN_MCP_PORT`, then `8000`) for Railway. (post-merge to `main`)
- **Removed the `VOLUME` instruction** from `Dockerfile.remote` — Railway's
  builder rejects it; persistence uses a Railway volume at `/data`. (post-merge to `main`)

### Docs
- README: analytics/auth coverage, Deployment Modes + Railway quickstart,
  Security (allowlist + import secret), token import/refresh, retargeted fork links.
- Added `FORK.md` (fork invariants + upstream-sync procedure) and `CLAUDE.md`
  (auto-loaded pointer for future sessions).

### Removed
- The `refresh-garmin-token` skill (`.claude/skills/`) was added then removed;
  the refresh procedure is kept out of the repo as a personal chat script. (PR #6)
