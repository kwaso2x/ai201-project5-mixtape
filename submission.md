# Project 5: Mixtape Bug Hunt — Submission

## AI Usage

I used AI throughout the project, but mostly for reading and understanding code fast, not
for finding the bugs. Here's an honest rundown of where it actually helped and where it
didn't.

**Getting oriented (Milestone 1).** The codebase was small but new to me, so I had the AI
go through the service, route, and model files and tell me what each module was responsible
for. I also asked it to trace two paths front to back: rating a song → notification, and
listening → streak update. This part was genuinely useful. I double-checked its summaries
against the actual files and the README's structure table and they matched up.

**Guessing vs. actually checking.** After reading everything I wrote down a guess for each
of the five issues. This is where AI let me down a bit. My first guess for **Issue #3** was
that the `song_tags` outer join with no `DISTINCT` would return the same song multiple times.
That sounds right, and honestly if I'd just asked the AI "is this the bug?" it probably would
have agreed with me. But when I actually reproduced it by hitting `/songs/search` and counting
the results, the count was correct and there were no duplicates. Only then did I dig into why
(SQLAlchemy's older `Query` automatically removes duplicate rows when you're selecting a whole
model). So I dropped #3 and picked #1 instead. Lesson: running the code beat trusting the
explanation.

**Reproducing the bugs (Milestone 2).** I wrote small scripts that call the real endpoints
through Flask's test client and compare the results to what's actually in the database. The
AI helped me with the boilerplate (setting up the app context, the test client, looking up
seed records), but I decided which seed data to use for each bug and how to force a Sunday
date for the streak test without mocking the clock. I got that idea from reading
`seed_data.py`.

**Fixing the bugs (Milestone 3).** Short, specific questions worked best:
- For **#1**, once I'd found the `today.weekday() != 6` part myself, I asked the AI to remind
  me what `weekday()` returns vs `isoweekday()` (weekday has Monday=0 and Sunday=6, isoweekday
  has Monday=1 and Sunday=7). That told me the check was just wrong and I could delete it,
  rather than needing a different number.
- For **#4**, I pasted `add_to_playlist` and `rate_song` and asked what the difference between
  the two was. It pointed out `rate_song` never calls `create_notification`. I checked that
  myself by reading both functions and by counting notifications before and after.
- For **#5** I didn't really need AI. The line sliced `songs[:-1]` while the docstring said it
  returns all the songs, so it was pretty obvious once I read it.

**Something AI wouldn't have caught.** While writing a test for #4, the test itself failed and
showed me a different bug in `add_to_playlist` — it adds songs in a way that doesn't fill in
the required `position` and `added_by` columns, so adding a brand new song crashes. Just
reading the code wasn't going to catch that; it took actually running a test against a real
database. It's not one of my three bugs so I left it alone, but I wrote it up below.

**Bottom line:** AI was great for reading code quickly and answering small factual questions,
but I didn't let it diagnose bugs on its own, and it was actually wrong about #3. Everything I
claim below I confirmed by reproducing the behavior and reading the exact line myself.

---

## Milestone 1: Codebase Map

Mixtape is a social music app built with Flask and SQLAlchemy on SQLite. Users share songs,
make collaborative playlists, rate songs, keep listening streaks, and see what their friends
are playing. The code is laid out in three layers: **routes → services → models**. Routes
handle the request and the JSON response, services hold all the actual logic, and models are
the database tables.

### Main files and what they do

| File | What it does |
|------|----------------|
| `app.py` | The Flask app factory (`create_app`). Sets up the SQLite database, creates `db = SQLAlchemy()`, registers the four blueprints (`/songs`, `/playlists`, `/users`, `/feed`), and runs `db.create_all()`. Because `db` is defined here and imported by everything else, running `python app.py` causes a double-import error, which is why you have to start it with `FLASK_APP=app:create_app flask run`. |
| `models.py` | All the SQLAlchemy models and the join tables (details below). |
| `seed_data.py` | Fills the database with test data (5 users, 13 songs, 3 playlists, 10 tags) so the endpoints return something real. |
| `routes/songs.py` | Endpoints for search (`GET /songs/search?q=`), song detail, rating (`POST /songs/<id>/rate`), and recording a listen (`POST /songs/<id>/listen`). |
| `routes/playlists.py` | Create a playlist, get a playlist, list its songs (`GET /playlists/<id>/songs`), and add a song. |
| `routes/users.py` | User profile, streak (`GET /users/<id>/streak`), notifications, and marking a notification read. |
| `routes/feed.py` | "Friends Listening Now" (`GET /feed/<id>/listening-now`) and the general activity feed. |
| `services/streak_service.py` | Records listening events and updates the day streak. |
| `services/feed_service.py` | Builds the "listening now" feed (recent, one entry per friend) and the activity feed. |
| `services/search_service.py` | Searches songs by title/artist (case-insensitive), joined to their tags. |
| `services/notification_service.py` | Makes and fetches notifications. Also holds `add_to_playlist` and `rate_song`, the two actions that are supposed to create notifications. |
| `services/playlist_service.py` | Makes playlists and returns their songs in order. |
| `tests/` | `test_streaks.py`, `test_search.py`, `test_playlists.py`. |

### The data model (`models.py`)

Six tables plus three join tables:

- **User** — `username`, `email`, `listening_streak`, `last_listened_at`. Has a friends
  relationship to other users through the `friendships` join table.
- **Song** — `title`, `artist`, `album`, `genre`, `shared_by` (points at a User), `share_note`.
  Connected to **Tag** through `song_tags`.
- **Tag** — just a `name`.
- **ListeningEvent** — one row every time someone plays a song (`user_id`, `song_id`,
  `listened_at`). This is what streaks and the feed are built on.
- **Rating** — `user_id`, `song_id`, `score` (1–5). There's a unique constraint on
  (user_id, song_id) so a user can only have one rating per song. Ratings are their own table,
  not a column on Song.
- **Playlist** — `name`, `created_by`, `is_collaborative`. Connected to Song through
  `playlist_entries`.
- **Join tables**: `friendships` (user to user), `song_tags` (song to tag), and
  `playlist_entries`. The last one is interesting because it has extra columns: `position`
  (so songs have a set order, not just whatever order they were added), `added_by`, and
  `added_at`.

### Data flow: adding a song to a playlist creates a notification

Say User B adds one of User A's songs to a playlist:

1. `POST /playlists/<playlist_id>/songs` goes to `add_song()` in
   [routes/playlists.py](routes/playlists.py#L43), which grabs `song_id` and `added_by` from
   the request body.
2. It calls `add_to_playlist(...)` in
   [services/notification_service.py](services/notification_service.py#L35).
3. That function loads the song, the user, and the playlist (returning an error if any are
   missing), adds the song to the playlist, and commits.
4. Then, if the person adding it isn't the person who originally shared it
   (`song.shared_by != added_by_user_id`), it calls `create_notification(...)` with type
   `"song_added_to_playlist"` so User A gets told about it.
5. User A sees it later through `GET /users/<id>/notifications`.

There's a similar path for rating: `POST /songs/<id>/rate` → `rate_song()`. But `rate_song`
saves the rating and never calls `create_notification`, which is exactly Issue #4.

Another flow: `POST /songs/<id>/listen` → `record_listening_event()` in
[services/streak_service.py](services/streak_service.py#L14) makes a ListeningEvent and then
calls `update_listening_streak(user, now)` to bump or reset the streak based on how long it's
been since the last listen.

### Things I noticed about how it's built

1. Every route just hands off to a service function right away. Routes only parse the request,
   turn `ValueError` into a 400/404, and return JSON. All the real logic is in `services/`.
2. Services raise `ValueError` when something isn't found or is invalid, and the routes catch
   it. There's no custom exception setup.
3. Every model has a `to_dict()`, so services return plain dicts and routes just jsonify them.
4. Timestamps are all UTC (`datetime.now(timezone.utc)`). The streak code even re-adds the UTC
   timezone to old stored dates, which was a hint to me that the date logic is fiddly.
5. Notifications only happen as a side effect of `add_to_playlist` and `rate_song`. There's no
   separate "create notification" endpoint.
6. The order of playlist songs lives in `playlist_entries.position`, so anything that returns
   playlist songs has to sort by it, and any off-by-one on that list is a likely bug.

---

## The five issues — my notes and plan

I read all five before picking. Each one matches a single service file. Here are my first
guesses just from reading the code:

| # | Issue | Service | My first guess |
|---|-------|---------|------------------|
| 1 | Streak keeps resetting | `streak_service.py` | There's a weird `today.weekday() != 6` (Sunday) check that seems like it would stop a normal streak from incrementing on Sundays. |
| 2 | Friends Listening Now shows people from yesterday | `feed_service.py` | Probably the recency window or a timezone thing in `get_friends_listening_now`. |
| 3 | Same song shows up twice in search | `search_service.py` | The outer join on `song_tags` gives one row per tag and there's no `DISTINCT`, so multi-tag songs would repeat. |
| 4 | Notified on playlist-add but not on rating | `notification_service.py` | `rate_song` never calls `create_notification`. |
| 5 | Last song in a playlist never shows | `playlist_service.py` | `get_playlist_songs` returns `songs[:-1]`, which chops off the last one. |

**My original plan** was to fix #5, #3, and #4 since those looked like the clearest ones. But
after trying to reproduce #3 (below) it turned out not to actually happen, so I switched to #1.

> **After Milestone 2:** #3 didn't reproduce (explained below). The outer join is there but it
> doesn't cause duplicates because of how SQLAlchemy handles it. I swapped in #1 instead.
> **Final three: #5, #4, #1.**

---

## Milestone 2: Reproducing the bugs (before changing anything)

For each one I wrote a little script that hits the real endpoints with Flask's test client and
compares against the database directly. Every run starts from a fresh `python seed_data.py`.

### Bug #5 — Last song in a playlist never shows up (`playlist_service.py`)

- **What I did:** called `GET /playlists/<Late Night Vibes id>/songs`.
- **Setup:** the "Late Night Vibes" playlist has 7 songs in `playlist_entries` (positions 1–7).
- **What happened:** the endpoint returned `count: 6`, and the last song by position,
  `'Free Throws'`, was missing.
- **Checked against the DB:** counting rows in `playlist_entries` for that playlist gave 7, so
  it was definitely dropping exactly one, the last one.

### Bug #4 — Notified when a song is added to a playlist but not when it's rated (`notification_service.py`)

- **What I did:** logged in as `nova` and did `POST /songs/<Crown Heights Anthem id>/rate` with
  `{"score": 5}`. That song was shared by `simone`, so the rater and sharer are different people.
- **What happened:** the rate call worked (status 201, rating saved) but simone's notification
  count stayed at 0.
- **Compared it to:** adding one of simone's songs to a playlist, which did bump her
  notifications from 0 to 1. So one action notifies and the other doesn't, which is exactly the
  complaint.

### Bug #1 — Streak keeps resetting (`streak_service.py`) *(picked instead of #3)*

- **What I did:** since `record_listening_event` uses `datetime.now()` internally, I called
  `update_listening_streak(user, now)` directly and passed in my own `now` so I could control
  the day. Case A: last listened Saturday 2026-07-11, now Sunday 2026-07-12 (two days in a row).
  Case B (for comparison): last listened Thursday, now Friday.
- **What happened:** Case A reset the streak from 5 down to 1, but Case B (same one-day gap,
  just not a Sunday) correctly went from 5 to 6. So it only breaks on Sundays, which matches
  the report.

### Bug #3 — Same song shows up twice in search (`search_service.py`) — couldn't reproduce it

- **What I tried:** `GET /songs/search?q=Borough` (that only matches one song,
  `'Crown Heights Anthem'`, which has 3 tags) and also a broad `GET /songs/search?q=a`.
- **What happened:** `q=Borough` gave 1 result, and `q=a` gave 13 results with 13 unique IDs.
  No duplicates at all.
- **Why:** `search_songs` uses `db.session.query(Song)`, and the older SQLAlchemy `Query`
  automatically removes duplicate rows when you select a full model like this. So even though
  the join produces one row per tag, they get collapsed back into unique songs before I ever
  see them. The join is a little sloppy but it doesn't actually cause the reported bug, so I
  moved on to #1.

---

## Milestone 3: Root cause analysis and fixes

Before I changed anything, `pytest tests/` gave me 3 failed and 10 passed. The three failures
(`test_playlist_returns_all_songs`, `test_playlist_returns_songs_in_order`,
`test_streak_increments_on_sunday`) lined up exactly with bugs #5 and #1, which was a nice
confirmation. The search dedup tests all passed, which backed up my finding that #3 doesn't
happen. After all my fixes it's 16 passed (I added a test file for #4).

### RCA — Bug #1: My listening streak keeps resetting

- **Issue:** #1 — "My listening streak keeps resetting" (`streak_service.py`).
- **How I reproduced it:** `record_listening_event` stamps the time itself, so instead I called
  `update_listening_streak(user, now)`, which takes `now` as an argument, so I could pick the
  exact day. I ran two cases: last listened Saturday / now Sunday (should increment), and last
  listened Thursday / now Friday (should also increment). The Sunday one reset from 5 to 1 while
  the Friday one correctly went 5 to 6. The repo's own `test_streak_increments_on_sunday` was
  also failing with `assert 1 == 2`, which confirmed it.
- **How I found the root cause:** I followed `routes/songs.py::listen` →
  `record_listening_event` → `update_listening_streak`. Looking at the if/elif/else, the reset
  is in the `else`. The only way a real consecutive-day listen (`days_since_last == 1`) ends up
  in the `else` instead of the increment branch is if the extra `and today.weekday() != 6` part
  is false, meaning `today.weekday() == 6`. I looked up that `weekday()` returns 6 for Sunday
  (Monday is 0, Sunday is 6), and my two test cases pinned it down to Sundays. That's when I was
  sure it was that exact line and not just "somewhere in the streak logic."
- **The root cause:** The increment branch was written as
  `elif days_since_last == 1 and today.weekday() != 6:`. Since `weekday()` is 6 on Sundays, any
  normal next-day listen that happens to land on a Sunday fails that condition, drops into the
  `else`, and resets the streak to 1 instead of adding 1. The weekday check doesn't match any of
  the streak rules in the docstring (which only care about how many days have passed, not which
  day it is), so it was just wrong logic.
- **My fix and side-effect check:** I deleted the `and today.weekday() != 6` part so it's just
  `elif days_since_last == 1:`. That puts it back to the actual rules: next day increments, a
  bigger gap resets, same day does nothing. For side effects I made sure the other streak cases
  still worked: `test_streak_does_not_double_count_same_day` (the `days_since_last == 0` path,
  which I didn't touch) and `test_streak_resets_after_skipped_day` (the reset for gaps bigger
  than a day, which still runs). I checked both sides of the boundary on purpose — Sunday now
  increments 5 to 6 just like Friday, and skipping a day still resets. All 5 streak tests pass.
- **AI usage:** I found the line myself, then asked AI to confirm `weekday()` vs `isoweekday()`
  so I knew whether to delete the check or swap in a different number. It confirmed deleting was
  correct.

### RCA — Bug #5: The last song in a playlist never shows up

- **Issue:** #5 — "The last song in a playlist never shows up" (`playlist_service.py`).
- **How I reproduced it:** `GET /playlists/<Late Night Vibes id>/songs`. I checked the database
  and that playlist has 7 rows in `playlist_entries`, with `'Free Throws'` at the highest
  position. The endpoint returned `count: 6` and `'Free Throws'` wasn't in the list. The test
  `test_playlist_returns_all_songs` was also failing (`assert 4 == 5`).
- **How I found the root cause:** I followed `routes/playlists.py::get_songs` →
  `get_playlist_songs`. The query part is fine — it joins `playlist_entries`, filters by the
  playlist, and orders by `position`. The problem is the very last line, where the return does
  `songs[:-1]`. What made me sure was that the docstring literally says it "returns all songs in
  the playlist," and the code was clearly not doing that.
- **The root cause:** The function ended with `return [song.to_dict() for song in songs[:-1]]`.
  The `[:-1]` cuts off the last item of the sorted list, so the highest-position song in any
  non-empty playlist just disappears. (For an empty playlist `[][:-1]` is still `[]`, which is
  why nobody noticed it on empty playlists.)
- **My fix and side-effect check:** I changed it to `return [song.to_dict() for song in songs]`.
  For side effects, all 3 playlist tests pass: `test_playlist_returns_all_songs` (now 5),
  `test_playlist_returns_songs_in_order` (still sorted by position), and
  `test_empty_playlist_returns_empty_list` (empty still gives `[]`). I specifically checked both
  ends — the empty playlist and the last song — since it's a boundary bug. The endpoint now
  returns `count: 7` with `'Free Throws'` included.
- **AI usage:** Didn't need any for this one. The `[:-1]` next to a docstring saying "all songs"
  was obvious once I read it.

### RCA — Bug #4: Notified when a friend adds my song to a playlist, but not when they rate it

- **Issue:** #4 — "I got notified when a friend added my song to a playlist but not when they
  rated it" (`notification_service.py`).
- **How I reproduced it:** As `nova`, I did `POST /songs/<Crown Heights Anthem id>/rate` with
  `{"score": 5}`. That song is shared by `simone` (so rater and sharer are different). The rate
  returned 201 and saved, but simone's notification count stayed at 0. When I added one of
  simone's songs to a playlist instead, her count went from 0 to 1, which showed the difference
  between the two actions.
- **How I found the root cause:** I followed `routes/songs.py::rate` → `rate_song`. Both
  "someone interacts with your song" actions are in the same file, so I read them next to each
  other. `add_to_playlist` ends with an `if song.shared_by != added_by_user_id:
  create_notification(...)` block, and `rate_song` just didn't have anything like that — it
  saved the rating and returned. That missing block was the giveaway.
- **The root cause:** `rate_song` correctly saves or updates the Rating and commits, but it
  never calls `create_notification`. `add_to_playlist` does, and `rate_song` doesn't, so the
  person who shared the song never hears about ratings. It's a missing step, not broken logic.
- **My fix and side-effect check:** After the commit I added the same kind of guarded
  notification that `add_to_playlist` uses:
  `if song.shared_by != user_id: create_notification(user_id=song.shared_by,
  notification_type="song_rated", body=f"{rater.username} rated your song '{song.title}'
  {score}/5.")`. The `song.shared_by != user_id` check keeps you from getting notified about
  your own rating, same as the playlist code. For side effects I added
  `tests/test_notifications.py`: rating someone else's song makes exactly one `song_rated`
  notification, rating your own makes none, and the playlist-add path still works. I also went a
  step past "does it still run" and confirmed the rating itself is unchanged — the returned
  Rating and the one-rating-per-user update behavior still work the same. Whole suite is 16
  passing.
- **AI usage:** I pasted the two functions and asked what was different between them, after I'd
  already read both. It confirmed `rate_song` had no notification call. I verified with the
  before/after counts.

> **A different bug I found while doing #4:** My notification test actually failed at first and
> showed me a separate problem in `add_to_playlist`. It adds a song with
> `playlist.songs.append(song)`, but the `playlist_entries` table needs `position` and
> `added_by` (both NOT NULL) and the append doesn't set them, so adding a brand new song throws
> an `IntegrityError`. It doesn't show up with the seed data (those rows get inserted directly
> with a position) or when the song is already in the playlist (the append gets skipped). This
> isn't one of my three bugs and I didn't change that code, so I just wrote my test so it
> doesn't depend on that broken path. Noting it here in case it's useful.

---

### Setup notes

- Made the virtual environment with standard CPython 3.13. My default `py` was the free-threaded
  `3.13t` build, which didn't have a prebuilt `greenlet` wheel and tried to compile it, so I used
  the regular 3.13 instead.
- `pip install -r requirements.txt` worked.
- `python seed_data.py` gave 5 users, 13 songs, 3 playlists, 10 tags.
- Made the `bugfix/mixtape` branch.
- App runs with `FLASK_APP=app:create_app flask run` and responds at `http://127.0.0.1:5000`
  (`GET /songs/search?q=a` returned 200 with results).

---

## Milestone 4: Commit history

`git log --oneline` on the `bugfix/mixtape` branch. One `fix:` commit per bug, each message
specific enough to tell which bug it is without opening the diff:

```
01c8ef7 docs: add AI usage section for final review
0e72a33 docs: add codebase map, reproduction notes, and root cause analyses
7c9775d fix: notify the song's sharer when someone rates their song
28aa5a0 fix: return all playlist songs instead of dropping the last one
071db00 fix: remove spurious Sunday guard that reset listening streaks
2dfdeaa Add .gitignore file and update README with setup instructions
7b64551 initial commit
```

The three bug fixes are `071db00`, `28aa5a0`, and `7c9775d`, each in its own commit and its own
service file. I kept the documentation in separate commits so the fix commits stay focused on
just the fix.

**Tests:** `pytest tests/` is 16 passed (it was 3 failed / 10 passed before, and those 3
failures were bugs #5 and #1; I added `tests/test_notifications.py` for #4).
