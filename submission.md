# Project 5: Mixtape Bug Hunt — Submission

## AI Usage

I used an AI coding assistant throughout, but as a navigation and verification partner rather
than a bug-finder. The honest breakdown:

**Codebase navigation (Milestone 1).** I had the AI read the service, route, and model files and
summarize each module's responsibility, then trace two real call chains
(rate → notification, listen → streak) top-down from route to service. This is where AI was most
reliably useful — condensing a small-but-unfamiliar codebase into a mental model quickly. I
cross-checked its file summaries against the actual code and the README's structure table; they
held up.

**Forming hypotheses vs. verifying them.** After orientation I formed hypotheses for all five
issues. This is where AI's limits showed: my initial hypothesis for **Issue #3** (that the
`song_tags` `outerjoin` with no `DISTINCT` would duplicate rows) was **plausible and wrong**. It
"looked" like a classic join-fan-out bug, and an AI reasoning from the code alone would have
happily agreed. Only by actually **reproducing it** — driving `/songs/search` and comparing the
returned count to distinct IDs — did I find the count was correct. The real reason (SQLAlchemy's
legacy `Query` de-duplicates single-entity results by primary key) only became clear once the
reproduction contradicted the hypothesis. Lesson reinforced: I did **not** let the AI's
code-only diagnosis stand; running the code is what settled it, and I swapped #3 for #1.

**Reproduction (Milestone 2).** I wrote reproduction scripts that drive the real endpoints via
Flask's test client and cross-check against direct DB queries for ground truth. AI helped scaffold
the boilerplate (app context, test client, seed lookups), but the *design* of each reproduction —
which seed record exposes which bug, crafting a deterministic Sunday date for the streak boundary
instead of mocking `datetime.now` — was mine, driven by reading `seed_data.py`.

**Debugging (Milestone 3).** Specific, bounded questions worked well:
- For **#1**, after I'd located the `today.weekday() != 6` clause myself, I asked the AI to confirm
  the `datetime.weekday()` (Mon=0…Sun=6) vs `isoweekday()` (Mon=1…Sun=7) convention — this told me
  the clause was simply spurious, not a wrong-constant bug.
- For **#4**, I asked "what's the structural difference between these two blocks?" comparing
  `add_to_playlist` and `rate_song`. The AI correctly identified that `rate_song` had no
  `create_notification` call. I verified by reading both functions and by before/after notification
  counts.
- For **#5**, no AI was needed — the `songs[:-1]` slice against a docstring promising "all songs"
  was self-evident.

**Where verification caught something AI-adjacent reasoning would miss.** While writing the #4
regression test, the *test failing* (not any AI suggestion) surfaced a separate latent bug in
`add_to_playlist` — appending via the relationship doesn't populate the NOT-NULL `position`/
`added_by` association columns. No amount of static reasoning about `rate_song` would have found
that; it took an actual assertion against a fresh in-memory DB. I documented it as out-of-scope.

**Net:** AI accelerated reading and boilerplate and answered narrow factual questions accurately.
It was unreliable — and once actively wrong (#3) — at diagnosing bugs from code alone. Every
diagnosis in this document was confirmed by reproducing the behavior and reading the specific line,
not by trusting an explanation.

---

## Milestone 1: Codebase Map

Mixtape is a social music app (Flask + SQLAlchemy, SQLite) where users share songs,
build collaborative playlists, rate songs, track listening streaks, and see what
friends are listening to. It follows a clean **route → service → model** layering:
routes parse input and format JSON responses, services hold all business logic, and
models define the data.

---

### Main files and their responsibilities

| File | Responsibility |
|------|----------------|
| `app.py` | Flask **application factory** (`create_app`). Configures the SQLite DB, initializes `db = SQLAlchemy()`, registers the four route blueprints under prefixes (`/songs`, `/playlists`, `/users`, `/feed`), and calls `db.create_all()`. The `db` object is defined here and imported everywhere else — that shared import is why `python app.py` triggers a double-import error and why you must launch with `FLASK_APP=app:create_app flask run`. |
| `models.py` | All **SQLAlchemy models** and association tables. Defines the data model (see below). |
| `seed_data.py` | Populates the DB with test data (5 users, 13 songs, 3 playlists, 10 tags) so endpoints return something meaningful. |
| `routes/songs.py` | Endpoints for searching songs (`GET /songs/search?q=`), song detail (`GET /songs/<id>`), rating (`POST /songs/<id>/rate`), and recording a listen (`POST /songs/<id>/listen`). |
| `routes/playlists.py` | Create a playlist, get playlist metadata, list a playlist's songs (`GET /playlists/<id>/songs`), and add a song to a playlist. |
| `routes/users.py` | User profile, listening streak (`GET /users/<id>/streak`), notifications list, and mark-notification-read. |
| `routes/feed.py` | "Friends Listening Now" (`GET /feed/<id>/listening-now`) and the general activity feed. |
| `services/streak_service.py` | Records listening events and updates the consecutive-day listening streak. |
| `services/feed_service.py` | Builds the "friends listening now" feed (recent, deduped one-per-friend) and the general activity feed. |
| `services/search_service.py` | Song search by title/artist (case-insensitive `ILIKE`), joined to tags. |
| `services/notification_service.py` | Creates/retrieves notifications; also owns `add_to_playlist` and `rate_song` (the write actions that *should* generate notifications). |
| `services/playlist_service.py` | Playlist creation and ordered retrieval of a playlist's songs. |
| `tests/` | `test_streaks.py`, `test_search.py`, `test_playlists.py`. |

---

### Data model (`models.py`)

Six entities plus three association tables:

- **User** — `username`, `email`, `listening_streak`, `last_listened_at`. Has a self-referential
  many-to-many `friends` relationship (via the `friendships` join table) and backrefs to shared
  songs, ratings, listening events, notifications, and playlists.
- **Song** — `title`, `artist`, `album`, `genre`, `shared_by` (FK → User), `share_note`.
  Many-to-many with **Tag** via `song_tags`.
- **Tag** — a simple `name`; genre/mood labels attached to songs.
- **ListeningEvent** — one row per play: `user_id`, `song_id`, `listened_at`. This is the raw
  signal behind both streaks and the feed.
- **Rating** — `user_id`, `song_id`, `score` (1–5), with a **unique constraint on (user_id, song_id)**
  so a user has at most one rating per song. Ratings live in their own table (not on Song).
- **Playlist** — `name`, `created_by`, `is_collaborative`. Many-to-many with Song via
  `playlist_entries`.
- **Association tables**: `friendships` (symmetric user↔user), `song_tags` (song↔tag), and
  `playlist_entries` — the important one, a **join table with extra columns**: `position` (explicit
  ordering — songs have a defined position, not just insertion order), `added_by`, and `added_at`.

---

### Data flow trace — sharing/adding a song triggers a notification

Example: **User B adds User A's song to a playlist.**

1. `POST /playlists/<playlist_id>/songs` hits `add_song()` in [routes/playlists.py](routes/playlists.py#L43).
   The route pulls `song_id` and `added_by` from the JSON body and validates they're present.
2. It calls `add_to_playlist(playlist_id, song_id, added_by)` in
   [services/notification_service.py](services/notification_service.py#L35).
3. That service loads the Song, the adding User, and the Playlist (raising `ValueError` → 404/400 if
   any is missing), then appends the song to `playlist.songs` and commits.
4. **Notification step:** if `song.shared_by != added_by_user_id` (i.e. someone *other* than the
   original sharer added it), it calls `create_notification(...)` with type
   `"song_added_to_playlist"`, creating a `Notification` row for the song's original sharer (User A).
5. User A later sees it via `GET /users/<id>/notifications` → `get_notifications()`.

A parallel flow exists for rating: `POST /songs/<id>/rate` → `rate_song()` in
`notification_service.py`. Notably, `rate_song` **saves the rating but does not currently call
`create_notification`** — which lines up with open Issue #4.

**Second flow — recording a listen updates the streak:**
`POST /songs/<id>/listen` → `record_listening_event()` in
[services/streak_service.py](services/streak_service.py#L14) creates a `ListeningEvent`, then calls
`update_listening_streak(user, now)` to increment/reset the streak based on the gap since
`last_listened_at`, then commits.

---

### Patterns I noticed

1. **Strict route/service separation.** Every route delegates immediately to a service function.
   Routes only parse request data, translate `ValueError` into HTTP 400/404, and `jsonify` the result.
   All business logic lives in `services/`. This is why the README says: if an endpoint misbehaves,
   trace it to the service.
2. **`ValueError` as the error channel.** Services raise `ValueError` for not-found / invalid input;
   routes catch it uniformly. There is no custom exception hierarchy.
3. **`to_dict()` everywhere.** Every model has a `to_dict()` for serialization, so services return
   plain dicts/lists and routes just `jsonify` them.
4. **Timezone-aware UTC timestamps.** Defaults use `datetime.now(timezone.utc)`. The streak code
   even defensively re-attaches `tzinfo=timezone.utc` to naive stored datetimes — a hint that
   date/boundary logic is delicate here.
5. **Notifications are a side-effect of write actions**, not their own endpoint — they're created
   inside `add_to_playlist`/`rate_song` in `notification_service.py`.
6. **The join table carries ordering.** `playlist_entries.position` means playlist retrieval must
   `ORDER BY position`, and any off-by-one slicing of that ordered list is a likely bug source.

---

## The Five Open Issues — orientation notes & plan

Read all five before choosing. Each maps to exactly one service file. My early hypotheses from
reading the code (to be confirmed/fixed in later milestones):

| # | Issue | Service | Early hypothesis |
|---|-------|---------|------------------|
| 1 | Listening streak keeps resetting | `streak_service.py` | `update_listening_streak` has an odd `today.weekday() != 6` (Sunday) condition that blocks a legitimate consecutive-day increment on Sundays. |
| 2 | Friends Listening Now shows people from yesterday | `feed_service.py` | Looks like a recency/cutoff or timezone-comparison issue in `get_friends_listening_now`. |
| 3 | Same song shows up twice in search | `search_service.py` | The `outerjoin` on `song_tags` produces one row per tag; no `DISTINCT` / dedup, so multi-tag songs duplicate. |
| 4 | Notified when a song is added to a playlist but not when rated | `notification_service.py` | `rate_song` saves the rating but never calls `create_notification`. |
| 5 | Last song in a playlist never shows up | `playlist_service.py` | `get_playlist_songs` returns `songs[:-1]` — an off-by-one that drops the final song. |

**Rough plan — three to fix first:** the clearest root causes are **#5** (`songs[:-1]` slice),
**#3** (missing `DISTINCT` on the tag join), and **#4** (missing notification call in `rate_song`).
I'll confirm each against the tests and by exercising the endpoints before committing fixes.

> **Update after Milestone 2:** Bug **#3 did not reproduce** (see below) — the `outerjoin`
> is latent but harmless because a legacy `Query` over a single entity de-duplicates by primary
> key. I swapped it for **Bug #1** (streak). **Final three: #5, #4, #1.**

---

## Milestone 2: Reproduction (no code changed yet)

I reproduced each candidate by driving the **real endpoints** through Flask's test client and
cross-checking against direct DB queries for ground truth. Scripts: `reproduce.py` /
`reproduce2.py` (kept out of the repo). All runs start from a fresh `python seed_data.py`.

### ✅ Bug #5 — The last song in a playlist never shows up (`playlist_service.py`)

- **How reproduced:** `GET /playlists/<Late Night Vibes id>/songs`.
- **Data condition:** the "Late Night Vibes" playlist has **7** rows in `playlist_entries`
  (positions 1–7).
- **Observed:** endpoint returns **`count: 6`**; the position-7 song **`'Free Throws'`** is
  absent from the response.
- **Ground truth:** `SELECT count(*) FROM playlist_entries WHERE playlist_id=…` → 7, so exactly
  one song is dropped — the last by position.
- **Root cause (confirmed):** `get_playlist_songs` returns `songs[:-1]`, slicing off the final
  element of the already-ordered list.

### ✅ Bug #4 — Notified when a song is added to a playlist, but not when rated (`notification_service.py`)

- **How reproduced:** as `nova`, `POST /songs/<Crown Heights Anthem id>/rate` with
  `{"score": 5}`. That song is shared by `simone`, so the rater ≠ sharer.
- **Observed:** rate endpoint returns **201** (rating saved), but `simone`'s notification count
  stays **0 → 0** — no `song_rated` notification is created.
- **Contrast (proves the asymmetry):** `POST /playlists/<Study Mode id>/songs` adding another of
  simone's songs raises her notifications **0 → 1**. The add-to-playlist path notifies; the rate
  path does not.
- **Root cause (confirmed):** `rate_song` persists the `Rating` but never calls
  `create_notification`, unlike `add_to_playlist`.

### ✅ Bug #1 — Listening streak keeps resetting (`streak_service.py`) *(adopted in place of #3)*

- **How reproduced:** called `update_listening_streak(user, now)` directly with a crafted `now`
  so the boundary is deterministic (no mocking of `datetime.now`). Case A:
  `last_listened = Sat 2026-07-11`, `now = Sun 2026-07-12` (consecutive days). Control case B:
  `last_listened = Thu 2026-07-09`, `now = Fri 2026-07-10`.
- **Data condition:** the reset only triggers when "today" is a **Sunday** — exactly the
  condition the issue reports.
- **Observed:** Case A (Sunday) resets **streak 5 → 1**; Case B (Friday), the *same* one-day gap,
  correctly increments **5 → 6**.
- **Root cause (confirmed):** the increment branch is
  `elif days_since_last == 1 and today.weekday() != 6:` — `weekday() == 6` is Sunday, so a
  legitimate consecutive-day listen on a Sunday skips the increment and falls through to the
  `else` reset.

### ❌ Bug #3 — Same song shows up twice in search (`search_service.py`) — could NOT reproduce

- **How attempted:** `GET /songs/search?q=Borough` (matches exactly one song, `'Crown Heights
  Anthem'`, which has **3 tags**) and the broad `GET /songs/search?q=a`.
- **Observed:** `q=Borough` → `count: 1`, 1 distinct id. `q=a` → `count: 13`, **13 distinct
  ids, 0 duplicates.**
- **Why:** `search_songs` uses `db.session.query(Song)` — a legacy `Query` selecting a single
  mapped entity. SQLAlchemy **uniquifies entity results by primary key**, collapsing the extra
  rows the `song_tags` `outerjoin` produces. The join is latent but never surfaces duplicates,
  so the reported behavior can't be triggered on this code path. Swapped for Bug #1.

---

## Milestone 3: Root Cause Analysis & Fixes

Baseline before any fix: `pytest tests/` → **3 failed, 10 passed**. The 3 failures
(`test_playlist_returns_all_songs`, `test_playlist_returns_songs_in_order`,
`test_streak_increments_on_sunday`) correspond exactly to bugs #5 and #1. The search de-dup tests
all **passed**, independently confirming #3 does not manifest. Final state after all fixes:
**13 passed** (plus a new test I added for #4).

### RCA — Bug #1: My listening streak keeps resetting

- **Issue:** #1 — "My listening streak keeps resetting" (`streak_service.py`).
- **How I reproduced it:** Because `record_listening_event` stamps `datetime.now()` internally, I
  reproduced against the underlying `update_listening_streak(user, now)` — which takes `now` as a
  parameter — so the calendar boundary is deterministic without mocking. Case A: `last_listened =
  Sat 2026-07-11`, `now = Sun 2026-07-12` (a genuine consecutive-day listen). Control B:
  `last_listened = Thu`, `now = Fri`. Case A reset the streak **5 → 1**; Case B, the identical
  one-day gap, incremented **5 → 6**. The repo's own `test_streak_increments_on_sunday` also
  failed (`assert 1 == 2`), confirming the Sunday-specific behavior.
- **How I found the root cause:** Navigation path: `routes/songs.py::listen` →
  `streak_service.record_listening_event` → `update_listening_streak`. Reading the branch logic,
  the reset happens in the `else`. The only way a consecutive-day listen (`days_since_last == 1`)
  falls into `else` instead of the increment branch is if the extra `and today.weekday() != 6`
  condition is False — i.e. when `today.weekday() == 6`. I confirmed with Python's docs that
  `datetime.weekday()` returns **6 for Sunday** (Mon=0 … Sun=6), and my two-case test pinned it to
  Sundays specifically. That was the "confident" moment — not just a suspicious area, but the exact
  clause and the exact day it misfires.
- **The root cause:** The increment branch was guarded by
  `elif days_since_last == 1 and today.weekday() != 6:`. `datetime.weekday()` returns 6 for Sunday,
  so whenever "today" is a Sunday, a legitimate consecutive-day listen fails that guard, falls
  through to the `else`, and the streak is **reset to 1** instead of incremented. The weekday check
  has no basis in the documented streak rules (which only care about the *gap* between calendar
  days, not which day it is) — it was spurious logic that corrupted the Sunday boundary.
- **My fix & side-effect check:** Removed the `and today.weekday() != 6` clause so the branch is
  simply `elif days_since_last == 1:`. This restores the documented rule: consecutive day →
  increment, gap > 1 day → reset, same day → no change. Side-effect checks: all 5 streak tests pass,
  including `test_streak_does_not_double_count_same_day` (the `days_since_last == 0` path is
  untouched) and `test_streak_resets_after_skipped_day` (the `else` reset for gaps > 1 day still
  fires). Both sides of the boundary verified: Sunday now increments (5→6) identically to Friday,
  and a skipped day still resets.
- **AI usage:** I located the suspicious clause by reading the code myself, then used AI to confirm
  the `datetime.weekday()` vs `isoweekday()` convention (weekday: Mon=0…Sun=6; isoweekday:
  Mon=1…Sun=7) before deciding the clause was simply wrong rather than needing a different constant.

### RCA — Bug #5: The last song in a playlist never shows up

- **Issue:** #5 — "The last song in a playlist never shows up" (`playlist_service.py`).
- **How I reproduced it:** `GET /playlists/<Late Night Vibes id>/songs`. Ground truth from the DB:
  `SELECT count(*) FROM playlist_entries WHERE playlist_id = …` returned **7**, and the highest
  `position` row is `'Free Throws'`. The endpoint returned **`count: 6`** with `'Free Throws'`
  absent. The repo test `test_playlist_returns_all_songs` also failed (`assert 4 == 5`).
- **How I found the root cause:** Path: `routes/playlists.py::get_songs` →
  `playlist_service.get_playlist_songs`. The query itself is correct — it joins `playlist_entries`,
  filters by playlist, and orders by `position` ascending. The defect is on the very last line: the
  return statement slices the ordered list with `songs[:-1]`. The docstring even claims "returns all
  songs in the playlist," directly contradicting the code — that mismatch was the confirming moment.
- **The root cause:** `get_playlist_songs` ended with
  `return [song.to_dict() for song in songs[:-1]]`. The `[:-1]` slice drops the **last element** of
  the position-ordered list, so the highest-position song in every non-empty playlist is silently
  omitted. (On an empty playlist, `[][:-1]` is still `[]`, which is why the empty case never
  exposed the bug.)
- **My fix & side-effect check:** Changed the slice to iterate the full list:
  `return [song.to_dict() for song in songs]`. Side-effect checks: all 3 playlist tests pass —
  `test_playlist_returns_all_songs` (now 5), `test_playlist_returns_songs_in_order` (ordering by
  `position` preserved), and `test_empty_playlist_returns_empty_list` (empty still returns `[]`).
  Boundary verified on both ends: the empty playlist and the last (highest-position) song both
  behave correctly. The endpoint now returns `count: 7` for "Late Night Vibes" with `'Free Throws'`
  present.
- **AI usage:** None needed for diagnosis — the `[:-1]` slice against a docstring promising "all
  songs" was self-evident on a careful read.

### RCA — Bug #4: Notified when a friend adds my song to a playlist, but not when they rate it

- **Issue:** #4 — "I got notified when a friend added my song to a playlist but not when they rated
  it" (`notification_service.py`).
- **How I reproduced it:** As `nova`, `POST /songs/<Crown Heights Anthem id>/rate` with
  `{"score": 5}`. That song is shared by `simone` (rater ≠ sharer). The rate endpoint returned
  **201** (rating persisted), but `simone`'s notification count stayed **0 → 0**. For contrast, the
  add-to-playlist path for one of simone's songs raised her count **0 → 1**, confirming the reported
  asymmetry: one interaction notifies, the other doesn't.
- **How I found the root cause:** Path: `routes/songs.py::rate` → `notification_service.rate_song`.
  The two "friend interacts with your song" actions live side by side in the same file, so I read
  them together and compared their structure (the AI prompt "what's the structural difference
  between these two blocks?" was useful here). `add_to_playlist` ends with a
  `if song.shared_by != added_by_user_id: create_notification(...)` block; `rate_song` had **no
  such block at all** — it committed the `Rating` and returned. That missing step, present in the
  sibling function, was the confirming moment.
- **The root cause:** `rate_song` correctly created/updated the `Rating` row and committed, but it
  never called `create_notification`. Unlike `add_to_playlist`, it had no notification step, so the
  song's original sharer was never told their song had been rated. The bug was a **missing action**,
  not incorrect logic.
- **My fix & side-effect check:** After the commit, I added the same guarded notification the sibling
  function uses:
  `if song.shared_by != user_id: create_notification(user_id=song.shared_by,
  notification_type="song_rated", body=f"{rater.username} rated your song '{song.title}' {score}/5.")`.
  The `song.shared_by != user_id` guard prevents self-notification when a user rates their own song
  (mirroring `add_to_playlist`). Side-effect checks: I added `tests/test_notifications.py` —
  rating another user's song creates exactly one `song_rated` notification; rating your own creates
  none; and the playlist-add notification path still fires. Full suite: **16 passed**. I also
  re-confirmed via the endpoint that a rate now moves the sharer's count 0 → 1 and that the returned
  `Rating` (and the unique-per-(user,song) update-in-place behavior) is unchanged.
- **AI usage:** Used AI to compare the two sibling functions structurally after I'd already read
  both; it confirmed the notification block was absent from `rate_song`. I verified by reading the
  code and by the before/after notification counts.

> **Out-of-scope bug discovered while fixing #4:** My notification regression test surfaced a
> *separate* latent defect in `add_to_playlist`: it adds songs via `playlist.songs.append(song)`,
> but the `playlist_entries` association table has NOT-NULL `position` and `added_by` columns that
> the relationship append does not populate — so adding a genuinely new song raises an
> `IntegrityError`. It doesn't surface with seed data (those rows are inserted directly with
> explicit `position`/`added_by`) or when the song is already in the playlist (the append is
> skipped). This is **not one of my three chosen bugs** and I did not modify that code path; I'm
> noting it here for completeness and wrote the sanity test to avoid depending on the broken
> branch.

---

### Setup verification (this milestone)

- ✅ Virtual environment created (standard CPython 3.13; the free-threaded `3.13t` default lacked
  prebuilt `greenlet` wheels and tried to compile from source).
- ✅ `pip install -r requirements.txt` succeeded.
- ✅ `python seed_data.py` → 5 users, 13 songs, 3 playlists, 10 tags.
- ✅ Branch `bugfix/mixtape` created.
- ✅ App runs via `FLASK_APP=app:create_app flask run` and responds at `http://127.0.0.1:5000`
  (`GET /songs/search?q=a` → 200 with results).

---

## Milestone 4: Commit History

`git log --oneline` on the `bugfix/mixtape` branch — one `fix:` commit per bug, conventional
format, each message specific enough to identify the bug without reading the diff:

```
01c8ef7 docs: add AI usage section for final review
0e72a33 docs: add codebase map, reproduction notes, and root cause analyses
7c9775d fix: notify the song's sharer when someone rates their song
28aa5a0 fix: return all playlist songs instead of dropping the last one
071db00 fix: remove spurious Sunday guard that reset listening streaks
2dfdeaa Add .gitignore file and update README with setup instructions
7b64551 initial commit
```

Three distinct bug-fix commits (`071db00`, `28aa5a0`, `7c9775d`), each isolated to one bug and its
service file; documentation is committed separately so the fix commits stay focused.

**Test suite:** `pytest tests/` → **16 passed** (baseline was 3 failed / 10 passed; the 3 failures
mapped exactly to bugs #5 and #1, plus a new `tests/test_notifications.py` covering bug #4).
