# Fork notes — what this fork adds and what must be preserved

This repository is a fork of [Taxuspt/garmin_mcp](https://github.com/Taxuspt/garmin_mcp).
It carries custom work on top of upstream.

**Provenance (see README "Credits" for links):** the OAuth2 remote server is from
**Tomas2D/garmin_mcp PR #124**; the historical-analytics and interactive-auth tools
are from **coloboxp/garmin_mcp PR #121**; the original project / sync upstream is
**Taxuspt/garmin_mcp**. This fork's own additions are the allowlist, secret-gated
token import, 429 fail-fast, Railway deploy, and the security hardening.

> **Upstream identity (important):** GitHub lists this fork's parent as
> `Tomas2D/garmin_mcp`, but our real upstream is **`Taxuspt/garmin_mcp`** (the
> original project; Tomas2D is itself a fork). Always sync from Taxuspt using the
> procedure below — do **not** click GitHub's "Sync fork" button or trust its
> "N commits behind" banner, which both compare against `Tomas2D` and fight our
> divergence.

**When merging upstream changes, the
features and invariants below must not regress.** After any upstream merge, run
the full test suite (`uv run pytest -m "not e2e"`) — every item here has test
coverage.

> **These invariants are CI-gated *and* merge-gated.** GitHub Actions runs the
> suite on every push and pull request to `main` (`.github/workflows/ci.yml`,
> Python 3.12/3.13), and a branch ruleset makes those checks **required**: a merge
> that regresses one of them cannot land on `main` at all, rather than landing red.
> `main` also takes no direct pushes, so every change arrives through a PR. See
> `OPERATIONS.md` for the ruleset detail and how to verify it is still enforcing.
> Still run the suite locally while resolving a merge — the gate is the backstop,
> not the first line of defence.

## What this fork adds

| Feature | Lives in | Notes |
|---|---|---|
| Historical analytics (8 tools) | `src/garmin_mcp/analytics.py` | Registered in **both** `remote.py` and `__init__.py`. Adapted from coloboxp/garmin_mcp PR #121. |
| Interactive auth (2 tools) | `src/garmin_mcp/auth_tools.py` | `check_garmin_auth`, `login_to_garmin`. Registered in `__init__.py` **only** (stdio). Adapted from PR #121. |
| Token utils additions | `src/garmin_mcp/token_utils.py` | `resolve_path`, `ensure_token_directory`, `without_token_env`, `_clean_config_value` (added, not replacing the existing functions). |
| Email allowlist | `config.py`, `oauth_provider.py` | `GARMIN_ALLOWED_EMAILS`; enforced in `handle_login_callback` before any Garmin contact. |
| Token import | `session_manager.py`, `oauth_provider.py`, `remote.py` | `create_session_from_token_blob`; login-page import + `POST /import-token`. Gated by `GARMIN_IMPORT_SECRET` + allowlist. |
| 429 fail-fast login client | `oauth_provider.py` (`_new_login_client`) | Excludes 429 from garth's retry `status_forcelist` so a rate-limited login isn't amplified. |
| Coach plan curation fix | `workouts.py` (`_get_garmin_coach_workouts`) | Surfaces the `trainingPlanDetailsDTO` fields that exist — race goal, workouts per week, registration date. Upstream reads only `trainingType`, which adaptive plans do not have. |
| Garmin Coach tools (3) | `workouts.py` | `get_coach_plans` (active + completed), `get_coach_plan_details`, `get_coach_plan_progress` (per-workout grades). All on `atp-api`, found by capturing Garmin Connect's own traffic. |
| Paired sensor battery (1 tool) | `devices.py` (`get_sensors`) | `/device-service/sensors` (garminconnect's `get_sensors()`) — battery level and last-connected, which `get_devices` omits. |
| Coverage additions (1 tool) | `gear_management.py` | `get_gear_activities` — the reverse of `get_activity_gear`, for auditing a shoe's or bike's accumulated mileage. Garmin's training-plan REST endpoints get no tools; see the invariant below. |
| Railway deploy | `railway.json`, `Dockerfile.remote`, `config.py` | `railway.json` pins the Dockerfile builder; `config.port` honors `$PORT`. |
| Explicit time zones | `times.py`; applied across `health_wellness`, `activity_management`, `activity_analysis`, `gear_management`, `training`, `weight_management`, `devices`, `analytics` | Every curated time is `*_gmt` (ISO, `Z`) plus `*_local` (ISO with its UTC offset, from the record's own offset, else the profile's `timeZone`). Raw payloads keep their shape and gain local siblings and `utcOffsetHours`. On a day the profile zone's clocks change, day-level payloads place each time by that zone and add `utcOffsetHoursAfterChange` and `clockChangeGmt` (`times.clock_change`). |
| Distance source check | `distance_check.py`; used by `activity_management.get_activity` | For runs, walks and hikes, `distance_check`: which sensor supplied distance (FIT message 22, undocumented) and the recorded distance against the GPS track's own length; warns past 5%. A paired strap set to supply pace and distance can overstate it: an HRM 600 set to Always read 24–40% long across six weeks of runs. |
| Diagnostics (1 tool) | `diagnostics.py`, `payload_recording.py`, `field_coverage.py` | `inspect_garmin`: runs one read-only tool with its Garmin replies recorded and returns them, optionally with the fields its output leaves out; or GETs one Garmin Connect API path. `find`/`fields` narrow a reply; replies cap at ~20 KB. Registered in both servers. |
| Health Snapshot & ECG (4 tools) | `health_snapshots.py` | Needs garminconnect 0.3.20 or later. `get_health_snapshots` / `get_health_snapshot`: the watch's two-minute readings, curated (heart rate, respiration, stress, SpO2 as avg/min/max; HRV RMSSD and SDRR; HR zones; device), times from the record's own GMT/local pair, per-second samples on request as seconds from the start. `get_ecg_recordings` / `get_ecg`: from `ghs.garmin.com`, curated from the live reply (rhythm, average heart rate, HRV RMSSD, wrist, symptoms, app version, device, and for one recording its lead and sampling); time from the GMT `startTime` epoch with the recording's own `timeZoneOffsetInSeconds`; the 128 Hz waveform only with `include_waveform`. |
| Health status (2 tools) | `health_wellness.py` (`get_health_status`, `get_health_status_range`) | Garmin's overnight health status against the athlete's normal ranges: HRV, respiration, resting heart rate, skin temperature (the deviation from baseline, in °C and °F as Garmin sends it) and SpO2. Not in upstream. |
| Power zones (1 tool) | `user_profile.py` (`get_power_zones`) | garminconnect 0.3.20's `get_power_zones()`: per sport, FTP and each zone from/to in watts and % of FTP; a floor of 0 above zone 1 is a zone the sport does not use. |
| Fastest splits (1 tool) | `activity_management.py` (`get_fastest_splits`) | garminconnect 0.3.20's `get_fastest_splits()`: Garmin's best 1K, mile, 5K (and longer) efforts in a date range, ranked per distance, with pace in the account's units and the activity_id. Bests come from each activity's recorded distance, as the description says; no distance check runs. |
| Running economy (2 tools) | `training.py` (`get_running_economy`, `get_running_economy_history`) | garminconnect 0.3.20's `get_running_economy()` / `get_running_economy_range()`: Garmin's score and classification, the latest as of a date, or each scored day or week over up to a year (Garmin's limit). Unscored periods are counted, not listed; keys Garmin adds pass through by name. The score is returned as Garmin sends it, with no unit, as Garmin Connect shows it; Garmin describes running economy as oxygen per kg per km, lower being less energy, so it has no account-unit companion. `get_running_economy` adds `band` and `next_band` from Garmin Connect's help table (`_ECONOMY_BANDS`), worked out from the score rather than Garmin's classification spelling. Weekly history periods are 7-day spans from `start_date`. `feedback` is Garmin Connect's coaching phrase for the classification (`_ECONOMY_FEEDBACK`), copied word for word from the website's `reportswidget.properties` (`re_feedback_<CLASS>`), since Garmin's reply carries only the classification. |
| Tool profiles cover every tool | `tool_profiles.py` | Each fork tool, and each upstream tool upstream left in no profile, is in its area's `GARMIN_TOOL_PROFILE`. A `devices` profile is added. The auth tools are in every profile, so a profile never stops a local server signing in again. `inspect_garmin` alone is in `NO_PROFILE_TOOLS`. `test_tool_profiles.py` fails on a tool in no profile, and `test_documented_counts.py` on a stale README profile table. Profiles apply to stdio only. |
| History checks | `tests/unit/test_no_history_in_code.py`, `tests/unit/test_no_history_in_docs.py` | Fails on a PR or issue number, a month and year, a date beside a verb of change, or a phrase about the code's past in any comment or docstring under `src/`, `scripts/` and `tests/`. Upstream's own lines that trip it are listed in `UPSTREAM_TEXT`, word for word; a listed line that has gone fails too. `tests/unit/test_no_history_in_docs.py` does the same for the reference documents (README, FORK, OPERATIONS, SECURITY, CLAUDE, `.github/WORKFLOWS.md`, `docs/`), with present-tense exceptions in `ALLOWED`. |
| Field-coverage check | `scripts/field_coverage.py` | Run locally with real Garmin tokens. Calls every read-only tool once, records the replies Garmin sent it, and lists the fields missing from the tool's output, by name only. A curated summary can drop a field Garmin sends, as one dropped the body battery level; this lists such fields. |
| Account-unit companions | `units.py`; applied in `activity_management`, `weight_management`, `gear_management`, `training`, `courses`, `workouts` | Beside each metric field, the same value in the account's units (`distance_miles`, `avg_pace_per_mile`, `elevation_gain_feet`, `weight_lb` for `statute_us`). Workout uploads accept pace text such as `10:30/mi`. |

## Invariants that must NOT regress

- **`inspect_garmin` stays read-only.** It runs only tools annotated read-only
  (never itself), and its endpoint mode calls `connectapi`, which only sends
  GET, on a rooted Garmin Connect path (no host, no `..`, no `//`). Recording is
  per request (a contextvar in `payload_recording.py`): a call made for one
  request is never recorded into another's, and the wrapped client is never a
  cache key (`profile_settings` unwraps it).
- **`mcp` stays capped `<2`.** mcp 2.x renames `mcp.server.fastmcp` -> `mcp.server.mcpserver`
  (`FastMCP` -> `MCPServer`); the server is not ported. Don't remove the upper bound
  until that port is done.
- **`garminconnect==0.3.21` stays pinned exactly** (`pyproject.toml` and `uv.lock`;
  `tests/unit/test_project_dependencies.py` checks both). Do **not** downgrade to
  0.2.x, and do not go below 0.3.5 (CVE-2026-54447: ≤0.3.4 writes the token store
  world-readable). Each version change is its own PR.
  - **garth is the fork's own dependency, not garminconnect's.** garminconnect
    (0.3.5 and later) has its own client and stores a DI token as one `garmin_tokens.json`
    (`di_token` / `di_refresh_token` / `di_client_id`), the blob the token-import
    page accepts. The fork uses garth (`garth>=0.5.17,<0.6.0`) for the remote
    server's browser login and MFA, and for the 429 fail-fast client;
    `session_manager.create_session_from_garth_tokens` turns garth's OAuth2 pair
    into that token file. A garminconnect version change leaves garth alone.
  - **What a version change has to keep working.**
    `tests/integration/test_garminconnect_client.py` drives a real `Garmin` client
    with only its HTTP session stubbed; run it against the new version before the
    PR. It covers:
    - request paths carry no query string: queries go in `params`, because newer
      releases refuse a path containing `?`;
    - after a credential login or MFA the tokens are saved before the profile
      loads (`client.login` / `client.resume_login`, then `dump`, then a login
      from the saved tokens), so a 429 on the profile cannot lose them; this
      holds in `garmin-mcp-auth`, the stdio server and `login_to_garmin`;
    - `MfaRequired` subclasses `GarminConnectAuthenticationError`, which
      `Garmin.login` re-raises instead of wrapping, so `login_to_garmin` answers
      `mfa_required`;
    - saved token files load and sign requests, and dumped ones are owner-only;
    - timed writes are placed in the profile zone, with the machine clock in UTC;
    - the requests behind the tools built on the library's own methods (Health
      Snapshot, ECG on `ghs.garmin.com` with the bearer token, sensors, power
      zones, fastest splits).
  - **Library methods or direct calls.** Upstream's direct `connectapi` calls stay
    as upstream wrote them, even where garminconnect has a method for the
    same request: changing them only adds merge conflicts. The fork's own direct
    calls move to a library method when it sends the identical request (path,
    query, headers), checked by a real-client test. The fork keeps its own call
    where the library is weaker, and says why.
- **Allowlist is fail-closed and holds at every token use.** An empty/unset
  `GARMIN_ALLOWED_EMAILS` rejects every login, and `load_access_token`,
  `load_refresh_token` and `load_authorization_code` refuse a user whose email
  is off the list (refused, not deleted, so restoring the email restores the
  connection).
- **Sign-ins return only to approved hosts.** Registration is open, so
  `register_client` refuses, and `get_client` filters out of stored clients,
  any redirect URI that is not loopback or https on
  `GARMIN_ALLOWED_REDIRECT_HOSTS` (default `claude.ai,claude.com`). The sign-in
  page names the requesting client and its return host. Without this, a
  stranger's app could register its own address and a link to the genuine
  sign-in page would hand it the account.
- **The login handler checks the sign-in is live before anything else**
  (`_pending_authorization`), so it never sends a password to Garmin for a
  made-up state: otherwise it is a password oracle and a Garmin lockout lever.
- **Token-import refusals precede the allowlist check**, so a wrong or missing
  import secret reads the same for every email.
- **Codes and refresh tokens are single use by the DELETE's rowcount**: the
  exchange that deletes nothing raises `invalid_grant`. A pending sign-in is
  claimed the same way before its code is minted (`_complete_auth_flow`), so two
  submits of one sign-in form mint one code. Pinned by
  `tests/unit/test_security_review_fixes.py`, with the race forced at that step.
- **Unauthenticated OAuth storage is bounded.** `/register` and `/authorize`
  are rate-limited per IP (`_OAuthEndpointRateLimit` in `remote.py`), expired
  codes and tokens are purged at startup and on each `/authorize`, and stored
  clients are capped at `MAX_REGISTERED_CLIENTS`, dropping the oldest unused.
- **Saved reports fail closed** on the remote server: a caller with no user id
  gets an error, never the stdio server's single store.
- **Token import is fail-closed and secret-gated.** `GARMIN_IMPORT_SECRET` (constant-time
  compare) is required on both the login-page import and `POST /import-token`; unset disables import.
- **No live-Garmin validation of imported tokens.** Validation is structural only — a live
  check would make the server a good/bad token oracle and re-introduce the 429 surface.
- **`auth_tools` is stdio-only** — registered in `__init__.py`, never in `remote.py`.
- **The remote server is stateless Streamable HTTP** (`stateless_http=True` in
  `remote.py`). Stateful servers on `mcp` <= 1.29.1 never reclaimed sessions
  (CVE-2026-59951), so any token holder could grow server memory without bound;
  1.30.0 caps and expires them, but its 30-minute idle expiry makes claude.ai
  report the first call after a quiet spell as failed. Stateless keeps no
  sessions at all. Nothing needs them: the caller is identified per request
  from the OAuth bearer token. `mcp` is floored at 1.30.0 in `pyproject.toml`.
  Pinned by `tests/integration/test_remote_end_to_end.py`, which drives
  authenticated requests from two users through the real remote stack.
- **Each tool call keeps its caller's identity on the worker thread.**
  `_ToolFilter` runs every tool body as
  `anyio.to_thread.run_sync(lambda: asyncio.run(...))` (upstream #449), so the
  remote server's per-request auth contextvar must cross onto a worker thread
  and into a fresh event loop for `get_client()` to resolve the right user.
  anyio carries it; a plain `threading.Thread` does not. If it is ever lost,
  remote calls fail closed ("client not available") rather than leak a client,
  but every call breaks. Pinned by `test_remote_mode_contract.py` with concurrent
  callers holding different tokens; it was confirmed to fail on a plain thread.
- **Remote registers through `remote.register_remote_tools()`, and nowhere else.**
  It routes every module through `garmin_mcp._ToolFilter` — the wrapper stdio
  uses — so remote tools get upstream's effect annotations and
  `structured_output=False` (bare FastMCP registration re-wraps every JSON string
  as `{"result": "<escaped json>"}`, doubling the payload, and attaches no
  annotations). It also withholds `REMOTE_EXCLUDED_TOOLS` — currently only
  `delete_activity` — plus any tool named in `GARMIN_DISABLED_TOOLS` (a
  deployment's choice; a name matching no tool is only logged), and **fails closed**: an exclusion naming no registered
  tool (an upstream rename) raises at startup instead of serving the tool. The
  count and contract tests call this same function, so documented remote counts
  are what is actually served. Pinned by `test_remote_mode_contract.py`, which
  asserts the stdio-minus-remote set as a literal: withholding a tool takes an
  edit to the test as well as to `remote.py`.
- **`Dockerfile.remote` must not use the `VOLUME` instruction** — Railway rejects it;
  persistence is a Railway volume mounted at `/data`.
- **`config.port` honors `$PORT`** for Railway: `GARMIN_MCP_PORT` first, then
  `$PORT`, then 8000.
- **`/data` persistence**: SQLite DB (`DB_PATH`) and per-user sessions (`SESSION_STORAGE_PATH`).
- **The images take uv by version and digest**, and the entrypoint takes
  ownership of `/data` whenever `/data` or `/data/garmin_sessions` is not
  `appuser`'s. These five deployment rules are pinned by
  `tests/unit/test_deployment_config.py`.
- **Login/MFA pages must HTML-escape reflected `state`/`error`** (anti reflected-XSS;
  the pages collect Garmin credentials). Use `_html_escape`, not raw f-string interpolation.
- **Access/refresh tokens are stored hashed at rest** (SHA-256 in SQLite); lookups
  hash the incoming token. Don't revert to storing/looking-up plaintext.
- **Access tokens last a day, refresh tokens 30 days** (`ACCESS_TOKEN_TTL`,
  `REFRESH_TOKEN_TTL` in `oauth_provider.py`). claude.ai renews with the refresh
  token, and a renewal it misses leaves the connector refused until the user signs
  in again, so renewals are kept to about one a day. `tests/unit/test_token_lifetime.py`.
- **The protected-resource metadata names the MCP endpoint.** `resource` is the
  server URL plus the MCP path (`https://<domain>/mcp`), served at
  `/.well-known/oauth-protected-resource` (where the 401 challenge points) and at
  `/.well-known/oauth-protected-resource/mcp` (the location RFC 9728 derives from
  the resource). RFC 9728 has a client, claude.ai among them, discard metadata
  whose `resource` is not the URL it requested. `tests/integration/test_remote_end_to_end.py`.
- **Per-user token dirs are owner-only.** `secure_token_dir()` runs after every
  token dump *and* `SessionManager` sweeps existing dirs at startup, so tokens on
  the volume are never left world-readable (CVE-2026-54447 residual).
- **The server process does not run as root.** `Dockerfile.remote` starts as root
  (Railway mounts volumes root-owned, at container start only), chowns `/data`, then
  drops to `appuser` via `gosu` in `scripts/docker-entrypoint.sh`. Do **not** replace
  this with a bare `USER` directive: the volume would be unwritable, and Railway's
  documented workaround (`RAILWAY_RUN_UID=0`) would just put it back to root.
- **Remote tools never read *or write* server filesystem paths.** A path names
  the SERVER's disk in remote mode, making it an arbitrary-file-read (or -write)
  primitive for any authenticated user. `upload_course` takes `gpx_base64` and
  refuses `gpx_path`; `download_activity_file` returns the bytes inline and
  refuses `output_dir`; `set_fit_download_dir` is refused outright (it is also
  process-global, so one caller would redirect every other user's downloads).
  **CI enforces this:** `tests/unit/test_remote_mode_contract.py` fails
  when any registered tool exposes a path-shaped parameter that is not on its
  reviewed `_GUARDED` list. Nothing else stops such a tool: with every module
  configured (the invariant below), it runs in remote mode.
- **Every tool module is `configure()`d in remote mode**, from
  `remote._CONFIGURED_MODULES`, with a `_ResolvingGarminProxy`. The proxy holds
  no client: each attribute access resolves the *calling user's* client via the
  per-request contextvar, so a tool written against the plain `garmin_client`
  global — which is how upstream writes every tool — works in both modes and
  never shares a client between users. Do not "simplify" this back to a single
  client captured at configure() time: that would hand one user's Garmin session
  to another. `test_remote_mode_contract.py` fails if a registered module is
  left unconfigured.
- **The workout feed under-counts a plan week; the ATP calendar does not.**
  An adaptive plan reserves days before generating workouts for them. The
  GraphQL `trainingPlanScalar` feed behind `get_garmin_coach_workouts` returns
  only generated workouts; `/atp-api/atp/athlete/calendar` behind
  `get_coach_plan_progress` also returns the reserved days, which arrive with a
  date and `completed: false` and **no workout or scheduled-workout id** (the
  "Stay Tuned for Details" entries in Garmin's app). Measured on plan
  1789330190 over 2026-09-13..09-26: 7 calendar entries against 5 generated
  workouts. Anything answering "how many sessions this week" from the feed
  alone is wrong. Pinned by `test_coach_progress_and_sensors.py`.
- **Recovery hours come from `recoveryTime`; `recoveryTimeChangePhrase` is not a
  reading.** Upstream's rule zeroes recovery whenever the phrase is `REACHED_ZERO`. A
  live post-run snapshot (2026-10-27, `AFTER_POST_EXERCISE_RESET`) carried
  `REACHED_ZERO` with `recoveryTime` 4320 — the 72h Garmin's app showed — and a
  recovery factor of 10 (POOR); that rule reads it as 0h and "recovered". The phrase
  describes what changed at the snapshot's event; when recovery has drained,
  Garmin sends the low minute value itself (that morning: 1). Garmin Connect's
  web client has no display text for the phrase and shows hours from
  `recoveryTime`. Snapshots come at wake-up, after an activity, and in occasional
  mid-day `UPDATE_REALTIME_VARIABLES` updates that record the countdown (seen
  2026-10-25: 10.2h after a run, 5.8h four hours later); each holds until the
  next, so values are reported with `as_of` and `input_context`, never
  as a live countdown. With no date given, `get_recovery_time_remaining`
  reports the most recent snapshot on any day (`resolved_as: latest_snapshot`),
  not the server's "today": on Railway's UTC clock it is already tomorrow every
  evening in New York, so a server-clock default reads "unavailable" while a 72h
  snapshot is current. Snapshots are filed under the athlete's local date, so it checks UTC
  tomorrow, today and yesterday, newest first, with no timezone lookup. _On
  merge:_ do not take an upstream change that lets the phrase alter the hours,
  or that defaults the date to the server's clock. Pinned by `test_recovery_live_snapshots.py`, built from
  the real payload and confirmed to fail on the upstream rule.
- **Garmin's "completed" means ended, not finished.** A cancelled (quit) plan is
  listed under `/atp-api/atp/athlete/completed` and carries `planCompleted: true`
  as well as a non-null `quit` — observed on plan 1789330190 after it was quit,
  2026-10-14. `get_coach_plans` therefore reports `status` as `active`,
  `completed`, `quit`, or `ended` (over, but quit could not be read), and never
  infers "completed" from the list alone. Pinned by
  `test_coach_progress_and_sensors.py`.
- **Metric fields are never replaced; account units are added beside them.**
  Garmin's API returns meters, m/s, and grams or kilograms whatever the
  account's setting (only activity weather follows it). `units.add_account_units`
  adds a companion after each metric field — miles, feet, mph, min/mile pace and
  pounds for `statute_us`; km, km/h and min/km pace for `metric`; miles and pace
  but kilograms for `statute_uk` — and never overwrites a key. An unknown unit
  system adds nothing, so output carries the metric fields alone (the shared test
  mock's `get_unit_system` returns a Mock, which reads as unknown). Swims keep
  meters: Garmin shows pool units and pace per 100. The unit system is the profile's
  `measurementSystem`, which garminconnect caches at login; reading it makes no
  API call. A change in Garmin Connect therefore reaches the remote server when
  `SessionManager` next restores the session (`CACHE_TTL`, one hour) and a stdio
  server on restart. Pace text in a
  workout's `pace.zone` bounds (`10:30/mi`, `5:00/km`) becomes m/s in
  `_normalize_workout_steps`, checked for the whole workout before any step
  changes; a bare `10:30` is rejected, since it could be per mile or per km.
  Temperatures get Fahrenheit on a US account only, and a difference (a
  range, a deviation) converts by x1.8 with no +32; centimeters get inches on
  statute accounts. Garmin's raw payloads hold bare grams under `weight`,
  `boneMass` and `muscleMass` in some places and kilograms under the same
  name in others (the FTP payload's `weight` is 73.0), so pounds for raw
  keys are added per payload (`units.add_gram_masses`), never by key name.
  Hydration follows the profile's own `hydrationMeasurementUnit` -- a US
  account can log water in milliliters -- not the measurement system.
  Decimal hours get h:mm text (`_hm`): 6.37 h is 6:22, not 6:37.
  _On merge:_ an upstream rewrite of one of these tools' `json.dumps` returns
  must keep the `add_account_units(...)` wrap. Pinned by
  `test_account_units_tools.py`, `test_more_account_units_tools.py` and
  `test_units.py`.
- **Times name their zone; local comes from the record before the profile.**
  Garmin mixes GMT, the watch's local time and epoch milliseconds, often
  under keys that do not say which, so a bare `start_time` can be GMT in one
  tool and local in the next (a 2:37 PM run's GMT start reads 6:37 PM), and the
  server's own clock is UTC on Railway. The rule (`times.py`):
  GMT under `*_gmt` as ISO ending in `Z`; local under `*_local` as ISO with
  its UTC offset, taken from the record's own offset when Garmin gives one
  (`timezoneOffset`, a `*Local` beside the `*GMT`, the FIT activity message),
  else from the profile's `timeZone` with a `local_time_zone` field saying
  so. Garmin's `*Local` epochs are the wall clock written as UTC, not real
  epochs (`times.wall_clock`). "Today" for defaults is the profile zone's
  (`local_today`). The profile zone is read once per Garmin client and cached
  on it -- never on the module proxy, which every remote user shares
  (`test_the_shared_proxy_is_never_the_cache_key`). Raw payloads keep their
  shape and keys and gain camelCase siblings (`eventStartTimeLocal`,
  `sleepStartLocal`, `utcOffsetHours`); their time *text* is
  also given its zone in place (`times.zone_garmin_times`): `*Gmt`/`*GMT`
  values end in `Z`, `*Local` values carry their offset (from their GMT
  partner, the record's `timezoneOffset`, the day's offset, else the profile
  zone), descriptor-named GMT columns in series rows end in `Z`, and FIT
  `date_time` values end in `Z`. Epoch numbers stay numbers. Garmin's exact
  strings are not kept: nothing reads them but Claude, and three of Garmin's
  own `*Local` fields have no offset anywhere. `tzdata` is a dependency: Windows has no system zone
  database. _On merge:_ keep the `_gmt`/`_local` names and do not reintroduce
  a bare time key or a server-clock "today". Pinned by `test_times.py` and
  `test_explicit_times_tools.py`.
- **A labelled value says what its key says.** A curated `*_gmt` value ends in
  `Z` and a `*_local` value carries its offset; `tests/units_times_contract.py`
  checks the values, not only the key names (`ZONELESS_LABELLED_VALUES` would
  list any exception, with its reason; it is empty). A record's own local
  clock with nothing beside it stays as sent: the profile zone is not where the
  watch was when travelling. A reply to a write is the exception that proves
  it: a weigh-in's local time is in the profile zone because garminconnect
  puts it there, so its reply carries that offset and the GMT time derived
  from it. A record offset of zero is the record's own (`_own_or`), never "no
  offset". Sleep, like the day series, names a clock change in the night
  (`utcOffsetHoursAfterChange`, `clockChangeGmt`). `profile_time_zone` keeps
  the zone last read for each Garmin account (by display name), so a refused
  settings read neither drops local times nor puts "today" on the server's UTC
  date. Pinned by `tests/integration/test_time_edge_cases.py`.
- **Timed writes are placed in the profile zone by garminconnect.** For a
  weigh-in, blood pressure, body composition and hydration, garminconnect
  reads a naive time as the profile's zone (its `personal-information`
  `timeZone`, one request per client) and fills "now" from it. The tools pass
  plain local wall-clock times and never convert them first, or the time
  shifts twice. Pinned by the timed-write tests in
  `tests/integration/test_garminconnect_client.py`, which run with the server
  clock in UTC.
- **The units/times contract is CI-enforced.** `tests/units_times_contract.py`
  holds the rules' checker and their one exceptions list, each with its reason.
  Three tests keep the audit's findings from coming back:
  - `tests/conftest.py` checks every tool call the suite makes for a
    statute_us account. Each metric field must carry the companion the
    converter would add, and each curated time must name its zone.
  - `test_units_times_sweep.py` calls every read-only remote tool once,
    against payloads shaped like the live ones. A new read-only tool must be
    added to its table.
  - `test_units_times_contract.py` scans the tool modules' source for
    time-like keys with no `_gmt`/`_local`, catching code no test reaches.

  In Garmin's own payloads, a `*Gmt`/`*GMT` time needs a `*Local` beside it
  (`times.add_local_siblings`, at the record's own offset) or a
  `utcOffsetHours` above it; the sweep's stand-in returns a fresh copy per
  call, since tools label payloads in place. A tool whose output carries
  `utcOffsetHours`, `local_time_zone`, `localTimeZone` or `utc_offset_hours`
  must name it in its description (checked by the sweep).
  Reintroducing a bare `start_time`, an unwrapped tool, a server-clock
  timestamp or a bare sleep epoch each fails these tests (checked
  2026-10-28). _On merge:_ fix a contract failure; do not widen the
  exceptions without a reason recorded beside it.
- **A sensor's `serialNumber` is per pairing, not per strap.** One HRM 600,
  paired a few times, came back from `/device-service/sensors` as three
  records with three serials (2026-10-28). `get_sensors` groups records by
  model and reports the latest, with `earlier_pairings`. Do not
  de-duplicate by serial. Pinned by `test_coach_progress_and_sensors.py`.
- **The fitnessstats endpoint is not in its documented units.** Behind
  `get_progress_summary_between_dates`, Garmin sends distance and elevation
  gain in centimeters, durations in milliseconds and calories pre-scaled by
  ~4.19 (verified 2026-10-28 against a run of known distance, time and gain).
  `training._PROGRESS_METRIC_UNITS` converts them; an unverified metric is
  passed through with `unit: "unknown"`, not guessed. _On merge:_ keep the
  table. Pinned by `test_training_tools.py`.
- **`protected` and `benchmark` are different fields, not aliases.**
  `protected` comes from the GraphQL workout feed, `benchmark` from the ATP
  calendar; neither service sends the other's key. They coincided on the single
  benchmark observed, which does not establish that they mean the same thing.
  Do not collapse them.
- **`performed_at` is device-local and carries no zone designator**, identical
  to the activity's `start_time_local` and four hours behind its
  `start_time_gmt` for this account. Appending `Z` when parsing shifts evening
  sessions onto the next day.
- **`performanceRating` semantics are unobserved.** Every sample so far is
  `GOOD`. Describe it as a per-workout rating from Garmin Coach; do not
  document a scale or what moves it until a different value appears.
- **No test performing a real Garmin login runs in the default CI selection.**
  This repository is public, so build logs are public: such a test prints live
  account data into them. Any module doing live auth must carry
  `pytestmark = pytest.mark.e2e`, and
  `tests/unit/test_live_auth_is_excluded_from_ci.py` fails when one does not —
  including new ones, since it detects the calls rather than listing files. Two
  dismissed CodeQL alerts rest on this exclusion, and a dismissal stays closed
  even after the exclusion breaks.
- **Training-plan data comes from GraphQL, not `trainingplan-service` REST.**
  Verified against a live enrolled adaptive (Garmin Coach) plan on 2026-09-19:
  `/trainingplan-service/trainingplan/plans` returns an **empty list** while a
  plan is active, and `.../fbt-adaptive/{plan_id}` returns **404** for a plan id
  taken from the working feed. No tool is built on those endpoints
  (`get_training_plans`, `get_training_plan_details` and
  `get_adaptive_training_plan_details` are not offered): an empty list reads as
  "you have no plans", which is worse than the tool not existing.
  Two sources work, and neither is `trainingplan-service`: the GraphQL
  `trainingPlanScalar` query used by `_get_garmin_coach_workouts`, and
  **`/atp-api/atp/athlete/plan?lang=en&athletePlanId=<id>`**, which is what
  Garmin Connect's own web client calls and what `get_coach_plan_details` uses.
  Confirmed on 2026-09-19 by capturing the browser's own traffic:
  `trainingplan-service/trainingplan/plans` returned `{"trainingPlanList": []}`
  even from an authenticated browser session with the plan active. Do not
  rebuild plan tools on `trainingplan-service`.
- **`_get_garmin_coach_workouts` must surface the `trainingPlanDetailsDTO`
  fields that exist.** Upstream reads only `trainingType`, absent on adaptive
  plans, so the key resolves to `None`, is dropped by the strip-`None` filter,
  and the whole DTO — the athlete's race goal included — is discarded.
  `tests/integration/test_coach_plan_curation.py` pins this against a real ATP
  payload; an upstream merge that reverts the curation fails it.
- **Per-user state is scoped by `user_id` in remote mode.** The analytics
  saved-report store is per-user; a shared file lets one authenticated user read
  or overwrite another's definitions.
- **One user per Garmin email.** Emails are stored trimmed and lowercased with
  Python's `str.lower`, as the allowlist compares them, and looked up exactly.
  At startup `_merge_case_variant_users` folds users whose emails differ only
  by case into the oldest: their tokens move to it, `SessionManager.merge_sessions`
  keeps the newer Garmin session, and `analytics.merge_saved_reports` combines
  saved reports. Pinned by `tests/unit/test_token_import.py`.
- **Analytics windows are calendar days, and rest days are zero.** Baselines,
  anomalies, lags and the weekly review select days by date, never by
  position in the list of days with data; the judged day is never in its own
  baseline. A day with no activity is zero on every activity metric when the
  activity list was fetched, unknown when it was not. Pinned by
  `tests/integration/test_analytics_tools.py`.
- **Analytics read the morning Training Readiness.** Garmin keeps a snapshot
  at wake-up and one after each activity, newest first, so the first entry is
  the post-workout score on a workout day (20 against the morning's 79 on a
  captured day). `analytics._morning_readiness` takes the `AFTER_WAKEUP_RESET`
  snapshot, else the earliest. Pinned by `tests/integration/test_analytics_tools.py`
  with the live payload from `test_recovery_live_snapshots.py`.
- **A rate limit stops an analytics fetch.** `_safe_call` reads a failed call
  as a day without that metric, except HTTP 429: every later call would fail
  the same way, and the days fetched so far would carry the baselines without
  saying so. It raises `GarminRateLimited`, no further request is made, and the
  tool answers with the days fetched out of those asked. Pinned by
  `tests/integration/test_analytics_tools.py`.
- **Today's still-accumulating metrics are partial.** `analytics._daily_rows`
  marks today's row (`partial_day`); `PARTIAL_DAY_METRICS` (steps, active
  calories, resting heart rate, average stress, activity duration, recovery
  pressure) on it are shown but never counted (`_counted`) until the day is
  over. Overnight metrics count for today. Pinned by
  `tests/integration/test_analytics_tools.py`.
- **Weeks follow the profile's first day of the week.** `times.first_day_of_week`
  reads `firstDayOfWeek` (monday, saturday or sunday; Monday if unreadable)
  for the custom report's weeks, the weekly review's `garmin_week` and the
  Garmin Coach request. Do not reintroduce ISO weeks or a fixed `monday`.
  Pinned by `tests/unit/test_times.py` and the analytics and workouts tests.
- **A runtime login reaches every tool.** On the stdio server every module's
  `garmin_client` and the resolver's global are one `_GarminProxy` over
  `_PendingGarminClient`; `login_to_garmin` activates its client there
  (`_PendingGarminClient.activate`), never by replacing only one of them.
  Pinned by `tests/unit/test_login_gate.py`.
- **Session work is locked per user.** `SessionManager` holds a user's own lock
  across a restore (a live Garmin login), a session write or a removal, and its
  shared lock only around the cache, so one user's slow restore never blocks
  another's calls. Replacing or removing a session first stops the cached
  client saving token refreshes (`_stop_token_writes`), so it cannot write the
  old tokens back. The sign-in and import handlers write sessions through
  `asyncio.to_thread`: a write waits for that lock, which a restore holds
  across live Garmin requests, and on the event loop the wait would stall
  every request. Pinned by `tests/unit/test_session_manager.py` and
  `tests/unit/test_token_import.py`.
- **A failed session restore says why, and is not retried at once.**
  `SessionManager.get_client` raises `SessionUnavailable` with a message by
  cause (`_restore_failure`): a 429 anywhere in the cause chain is a rate limit
  and an outage or server error is unreachable, and both say the session is
  kept and to try again; only a rejection (garminconnect's authentication
  error, a 401/403 from 0.3.21 on) says to re-authenticate. For the backoff in
  `_RESTORE_BACKOFF_SECONDS` (120 s after a 429) calls get the same answer
  without a Garmin request; saving or removing the session ends it. Telling a
  rate-limited user to sign in again sends one more login into the limit.
  Pinned by `tests/unit/test_session_manager.py`.
- **The browser login path returns ONE generic error** (`_GENERIC_LOGIN_ERROR`)
  for both "not allowlisted" and "bad credentials" — distinct messages let an
  attacker enumerate allowlist membership by differencing. Log the specific
  reason server-side instead.
- **Untrusted values are sanitised before logging** (`_safe_log`): embedded
  CR/LF in an email would otherwise forge log lines. Request-derived values are
  sanitised **at their source**, not at each log site — `_client_ip()` escapes and
  bounds the value it returns, so a caller cannot reintroduce the hole by
  forgetting to wrap it.
- **Caller-supplied text never becomes a filename unfiltered.**
  `upload_course` passes `course_name` through `_safe_upload_filename()` before
  using it as a multipart filename (strips directory components, quotes and
  CR/LF that would otherwise land in a `Content-Disposition` header).
- **Rate-limit keying uses `X-Real-IP`**, then the last `X-Forwarded-For` hop,
  then the connecting peer (`_client_ip`). Railway passes `X-Forwarded-For` on
  as the client sent it, without adding the address that connected (verified
  2026-12-01: eleven `/register` requests, each with a different made-up
  `X-Forwarded-For`, all passed a limit of ten). Keying on it lets anyone take
  a fresh bucket per request. Railway replaces any `X-Real-IP` a client sends
  with the connecting address (verified 2026-12-01: the same test faking
  `X-Real-IP` too ended in a `429`, logged against the real address). The
  eleven-request test in OPERATIONS.md ("Verifying the configuration") checks
  it; it must end in a `429`.
- **Auth endpoints are rate-limited** (`/login`, MFA callback, `/import-token`) via `_RateLimiter`.
  The login limiter is keyed on **email + client IP**, never email alone: email-only
  keying let anyone lock an allowlisted account out indefinitely.
- **Remote responses carry security headers** via `_SecurityHeadersMiddleware`
  in `remote.py` (HSTS, nosniff, `X-Frame-Options: DENY`, strict CSP,
  `Referrer-Policy: no-referrer`). The remote server is served through this
  wrapper, not bare `FastMCP.run()` — keep the wrapper on the run path.
- **The CSP's `form-action` lists every sign-in return host.** Browsers apply
  `form-action` to the redirect that follows a form submission, and the sign-in
  and token-import forms end in a 302 to the OAuth client's redirect URI. So
  `security_headers()` lists `'self'`, loopback on any port, and `https://<host>:*`
  for each host in `GARMIN_ALLOWED_REDIRECT_HOSTS` (the same set
  `redirect_uri_allowed` accepts). With `'self'` alone the form submits and the
  browser then stops at the last hop: no client ever receives its code.
  `tests/integration/test_signin_redirect_browser.py` signs in through Chromium
  to claude.ai and to loopback, with a `'self'`-only control that must be
  blocked; CI installs Chromium for it and fails rather than skips without it.

## Why these changes (decision log)

Read this before reconciling an upstream merge — it explains the *intent* behind
each divergence so a merge doesn't silently undo a deliberate decision.

- **Pin `garminconnect==0.3.21`.** Why: the stored-token format and session restore
  (`session_manager`, token import) depend on the 0.3.x client API
  (`garmin.client.dumps/loads/dump`, di-token fields); 0.2.x is incompatible.
  0.3.5 is the security floor: ≤0.3.4 writes `garmin_tokens.json` world-readable
  (CVE-2026-54447); `session_manager` also chmods the token dir itself as
  defence in depth. _On merge:_ upstream pins its own version; keep this one
  unless the change runs `tests/integration/test_garminconnect_client.py` and
  re-verifies token import and session restore.

- **`auth_tools` is stdio-only.** Why: in remote mode, authentication happens
  through the OAuth login page; `login_to_garmin` exists so the *stdio* server can
  start without tokens and authenticate at runtime. Registering it in `remote.py`
  would expose a redundant, confusing second auth path. _On merge:_ keep it out of
  `remote.py`.

- **`delete_activity` is stdio-only** (an upstream tool). Why: it is
  irreversible, and an activity is a record, not a plan — Garmin Coach grades it,
  and training load, acute/chronic balance and every historical analytic here
  are computed from it. Its `confirm=true` gate stops an accidental call but not
  a deliberate one, and on the remote server the caller is a model acting on
  whatever content it was handed. `delete_workout` and `delete_course` stay
  exposed: a workout or course is recreatable. _On merge:_ keep it in
  `REMOTE_EXCLUDED_TOOLS`; if upstream renames it, startup fails until the
  exclusion is updated.

- **Email allowlist, fail-closed.** Why: the remote server is publicly reachable
  (claude.ai); without a gate, anyone who completes a Garmin login could attach an
  account. Fail-closed means a misconfiguration (unset var) denies access rather
  than opening it. _On merge:_ don't change the default to fail-open.

- **429 fail-fast login client.** Why: garth retries on HTTP 429, turning one login
  into ~4 hits on Garmin's rate-limited OAuth endpoint and deepening the throttle
  ("too many 429 error responses"). Failing fast hits Garmin once. The alternative
  (more retries/backoff) was rejected because it amplifies the limit. _On merge:_
  keep 429 out of the client's retry `status_forcelist`.

- **The remote login stays on garth.** Why: garminconnect (0.3.0 and later) calls
  garth deprecated and offers its own resumable MFA login, but that login runs a
  chain of strategies (up to about 11 credential POSTs) and has no setting to
  stop at the first 429. From Railway's datacenter IP that deepens Garmin's
  throttle, which the fail-fast client above exists to avoid. Token import is
  the main remote path and needs neither. _Revisit_ if garth stops working with
  Garmin's SSO, rebuilding fail-fast on garminconnect's single-strategy option.

- **Token import (login-page paste + `POST /import-token`).** Why: Garmin
  rate-limits its OAuth token-mint endpoint from datacenter IPs, so the server
  often can't complete a login even with a correct MFA code. Minting on a
  residential IP and importing sidesteps this entirely. _On merge:_ preserve both
  import paths.

- **No live-Garmin validation of imported tokens.** Why: validating a pasted token
  against Garmin would (a) make the endpoint a good/bad token *oracle* and (b)
  re-introduce the datacenter-IP 429 surface (server calling Garmin). We gate with
  a secret instead. _On merge:_ keep validation structural-only.

- **Import-secret gating, fail-closed, on both paths.** Why: an email is not a
  secret. Gated by email alone, the import lets anyone who knows an allowlisted
  email overwrite that user's session with a bogus token (a DoS).
  The shared secret is the proof-of-authorization. _On merge:_ keep both paths
  gated with a constant-time compare; unset secret disables import.

- **No `VOLUME` in `Dockerfile.remote`.** Why: Railway's builder rejects the
  Docker `VOLUME` instruction; persistence is a Railway volume mounted at `/data`.
  _On merge:_ don't reintroduce `VOLUME`.

- **`$PORT` fallback in `config.py`.** Why: Railway injects a random `PORT` and
  routes external traffic to it; the app must bind there. Precedence is
  `GARMIN_MCP_PORT` > `PORT` > `8000` so an explicit override still wins. _On
  merge:_ keep the fallback.

- **`railway.json` pins `Dockerfile.remote`.** Why: the bare `Dockerfile` runs the
  *stdio* server (no HTTP port); without the pin, Railway auto-detects it and
  deploys a container that can't serve traffic. _On merge:_ keep the pin.

- **Refresh skill kept out of the repo.** Why: by preference, the token-refresh
  procedure lives as a personal chat script, not a committed skill; the
  `/import-token` endpoint remains for automation. _On merge:_ don't re-add a
  committed skill unless intended.

## Updating from upstream (sync procedure)

You are never obligated to sync. Pull upstream only when you want a specific fix
or feature. Each sync is a deliberate, tested operation — never a blind merge.

**Fastest path:** open a Claude Code session in this repo and say something like
*"the upstream we forked from has updated — show me what's new and how we'd bring
it in."* `CLAUDE.md` routes here; the session follows the steps below.

**What an "update from upstream" request should produce — BEFORE merging anything:**

1. Fetch upstream and list what's new since the last sync (`git log main..upstream/main`).
2. **Triage each upstream change into three buckets and report them to the user:**
   - *Safe to take* — doesn't touch this fork's customized files/areas.
   - *Overlaps our work* — touches a conflict-prone file (below); reconcile using
     the decision log above so our intent is preserved.
   - *Conflicts with an invariant* — would regress something in "Invariants" /
     "Why these changes"; flag it explicitly and ask the user before proceeding.
3. Present the integration plan (what we take as-is, what we reconcile and how,
   what we drop or flag) and get the user's go-ahead.
4. Only then merge on a branch, resolve conflicts per that plan, run the full
   suite, and land it if green.

Do not silently merge — the value is the review, not the merge.

### Upstream PRs taken before upstream merged them

Upstream squash-merges, so when it merges one of these PRs the commit on
`upstream/main` will not match the one cherry-picked here, and the next sync
shows the same change again. For each: take upstream's merged version, keep
what the last column says, and check the PR's tests still pass.

| Upstream PR | Change | Taken | Keep on sync |
|---|---|---|---|
| #482 | Heart-rate summaries ignore null samples | as-is | — |
| #483 | Course details keep an explicit zero distance or elevation | as-is, conflict resolved | the fork's `_course_activity(data)` in place of upstream's `activity` line |
| #484 | Negative pagination offsets are refused | as-is | — |
| #496, #497, #500, #501, #503 | FIT summary: heart-rate drift, grade buckets, climbs and temperature weighted by recorded time; climbs end at the first flat sample | as-is | — |
| #505 | Energy balance excludes the partial current day and future days | as-is, conflict resolved | today from `local_today(get_client())` (the profile's time zone), not the server's date; the docstring says so |
| #507 | Scheduling returns the calendar entry's `scheduled_workout_id` | as-is, conflict resolved | the fork's Garmin Coach constants beside `_schedule_response_id`; its "PR #295" lines are in `UPSTREAM_TEXT` |
| #488 | `get_activity_fit_messages`: `fields` selection, `compact`/`columnar` output, every reply under 1,000,000 characters (`truncated_by_size`, `next_offset`), record field 108 decoded as `enhanced_respiration_rate` | as-is (both commits), conflict resolved | both docstring paragraphs: the fork's note on FIT times (UTC values end in Z) and upstream's on the formats |
| #492 | `get_activity_fit_messages`: names undocumented Garmin FIT fields with confidence tags (`field_aliases`: evidence and the firmware each was checked on, flagging other firmware; renamed fields keep `raw_name`, and `unknown_NNN` still selects them), `output_format="device_summary"` (one row per sensor: product, firmware, battery, connects, wrist against strap heart-rate coverage), `every_n` record thinning | as-is (its eight commits after #488's two) | its docstring line on how renamed fields were matched is in `UPSTREAM_TEXT`; `distance_check` reads message 22 by field number through its own parser, which #492 does not touch; the `device_summary` sensor times as `first_seen_gmt`/`_local` and `last_seen_gmt`/`_local` (local at the activity message's offset), not upstream's bare `first_seen`/`last_seen` (`tests/integration/test_fit_device_summary_times.py`) |
| #512 | Read tools, and upstream writes that leave the same state when repeated, report `idempotentHint` true | as-is | the fork's `_FORK_IDEMPOTENT_TOOLS` (`save_custom_health_report`) unioned into `IDEMPOTENT_TOOLS` |
| #476 | `update_workout`: replace a saved workout's definition in place, keeping its id | as-is, conflict resolved | in the `workouts` profile; `idempotentHint` via `_FORK_IDEMPOTENT_TOOLS`; its description's added line on pace text ("10:30/mi"), which the fork's step normaliser converts; tool counts stdio 184 / remote 181 |
| #516 | Run workout builders leave out a warm-up or cool-down of 0 minutes | as-is | — |
| #517 | `get_training_load_trend` skips a day whose training-status record is an earlier day's, instead of relabelling it | as-is | — |
| #487 | `get_vo2max_trend` chooses the running or cycling series by sport, not by which has more records | as-is | — |
| #519 | `get_power_duration_curve` keeps running subtypes (`virtual_run`) by `parentTypeId` | as-is | — |
| #511 | Nutrition summary's daily goals | **adapted** | the fork's flat `*_goal` fields, not upstream's nested `goals` object; #511's addition is `adjusted_carbs_goal`, `adjusted_protein_goal`, `adjusted_fat_goal`; the fork also gives the micronutrient goals (`added_sugars_goal` … `vitamin_d_goal`) |

**Manual procedure:**

One-time — wire the upstream remote:

```bash
git remote add upstream https://github.com/Taxuspt/garmin_mcp.git
```

Each sync:

```bash
git fetch upstream
git log --oneline main..upstream/main      # what's new upstream since last sync
git diff main...upstream/main              # full upstream diff

git switch -c sync-upstream-$(date +%Y%m%d)
git merge upstream/main                     # or: git rebase upstream/main
# resolve conflicts, preserving the invariants above

uv run pytest -m "not e2e"                  # MUST pass before going further

git push -u origin sync-upstream-$(date +%Y%m%d)
# then open a PR: `main` takes no direct pushes, and the four required checks
# must go green before it can merge. Railway redeploys once the PR lands on main.
```

**Conflict-prone files** (this fork customized them, so upstream edits here often
collide): `src/garmin_mcp/__init__.py`, `remote.py`, `oauth_provider.py`,
`config.py`, `token_utils.py`, `session_manager.py`, `pyproject.toml`,
`Dockerfile.remote`. Add to those the **tool modules** where this fork rewrote
tool bodies (units and times, curation): `health_wellness.py`,
`nutrition.py`, `courses.py`, `training.py`, `workouts.py`,
`activity_management.py`, `activity_analysis.py`, `weight_management.py`.

**Tool signatures are upstream's.** A tool takes `ctx` only when it uses it
for more than finding the caller's client: `get_client()` reads the caller
from the request's contextvar and ignores any `ctx`. So an upstream tool keeps
upstream's signature line, and upstream inserting a new tool before an existing
one merges cleanly instead of overlapping that line. 154 of upstream's 158
tools have upstream's exact parameters; the other four take parameters this
fork adds (`get_activity_fit_messages`, `create_manual_activity`,
`upload_course`, `get_body_battery`). The analytics report tools keep `ctx`
for the caller's user id. `tests/unit/test_tool_signatures.py` fails on a tool
whose `ctx` is used for nothing else. Tool bodies still call `get_client()`
where upstream writes `garmin_client`: through the module proxy every call
would gain the stdio server's call timeout and error hints ("Re-run
'garmin-mcp-auth'"), which are wrong advice on the remote server.

**Watch items during conflict resolution:**

- `pyproject.toml` — keep `garminconnect==0.3.21` (0.3.5 minimum; CVE-2026-54447)
  unless you re-verify token import.
- `__init__.py` / `remote.py` — ensure `analytics` stays registered in both,
  `auth_tools` stays registered in `__init__.py` **only**, and the `/import-token`
  route survives.
- `Dockerfile.remote` — ensure no `VOLUME` instruction was reintroduced, and it
  still installs from `uv.lock` (reproducible deploys), not a fresh resolve.
- `config.py` — keep the `$PORT` fallback, the allowlist, and the import secret.
- `README.md` — keep this fork's README and port over only upstream's new tool descriptions.
- **New upstream tools need no migrating.** Upstream is stdio-only, so its
  tools call the module-global `garmin_client` directly. In remote mode that
  global is a `_ResolvingGarminProxy`, so those tools work unchanged. These
  checks catch what does need attention, all automatic:
  - a **new module** must be added to `remote._CONFIGURED_MODULES` *and* have
    `register_tools()` called on it; the contract test fails if they diverge.
  - a **new tool taking a path** fails the path-guard test until it refuses that
    path in remote mode. Do not add it to `_GUARDED` to make the test pass —
    `_GUARDED` records tools that already refuse.
  - a **new tool** fails `test_tool_annotations.py` until it is classified in
    `tool_annotations.py`. Fork tools go in the `_FORK_*` sets at the bottom,
    which union into upstream's, so upstream's own lists keep merging cleanly.
  - a **new tool** fails `test_tool_profiles.py` until it is in a profile in
    `tool_profiles.py`, or in `NO_PROFILE_TOOLS` with the reason. The README
    profile table's sizes are checked too.
  - an upstream comment that reads as history fails
    `test_no_history_in_code.py`. Upstream's text is kept word for word, so
    list the line in `UPSTREAM_TEXT` under its file rather than rewording it,
    and drop any listed line the merge removed.
- **Watch for helper-signature drift — it does not show up as a conflict.**
  Upstream drops the `client` argument from module helpers (the proxy makes
  it unnecessary). Taking upstream's side of a hunk that changes a
  helper's signature, or drops a local our code still uses, leaves code
  *outside* the hunk inconsistent: it merges cleanly and raises `TypeError` or
  `NameError` on first call, and the broken callers can sit in no conflict
  hunk at all. When a hunk changes a helper's signature, grep every call site
  across the package and adopt upstream's caller text along with the helper.

**Check what the tools leave out.** The suite runs on synthetic replies, so it
cannot see a field Garmin sends that a tool drops. After a sync that touches a
tool module, run the coverage check on a machine with real Garmin tokens and
review any field newly listed against the previous run:

```bash
uv run python scripts/field_coverage.py --output field_coverage.txt
```

The report holds field names and counts only, never values, but it shows which
of your data types have data, so it stays out of the repo (`.gitignore` covers
`field_coverage*.txt`).

**Definition of done:** suite green, invariants intact, tool counts stdio 184 / remote 181.

## Expected state after a clean build

- Full suite: `uv run pytest -m "not e2e"` → all pass.
- Tool counts: **stdio 184**, **remote 181** (`auth_tools` and `delete_activity` are stdio-only).
- Documented counts are test-enforced: `tests/unit/test_documented_counts.py`
  fails when `CLAUDE.md`, `FORK.md` or `README.md` disagrees with the tools
  actually registered, so these figures cannot go stale unnoticed.

## History

What changed and when, upstream syncs included, is in `CHANGELOG.md`; this
file holds only what is true now. Operational detail is in `README.md`
(Remote Mode, Security, Token import / refresh) and `OPERATIONS.md`.
