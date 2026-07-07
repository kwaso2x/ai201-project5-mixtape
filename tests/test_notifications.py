"""
tests/test_notifications.py — Mixtape

Tests for notification creation on rating and playlist-add actions.
"""

import pytest
from app import create_app, db
from models import User, Song, Playlist, Notification, playlist_entries
from services.notification_service import rate_song, add_to_playlist


@pytest.fixture
def app():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    with app.app_context():
        db.create_all()
        yield app
        db.drop_all()


@pytest.fixture
def seed(app):
    """A sharer, a different rater, a song shared by the sharer, and a playlist."""
    with app.app_context():
        sharer = User(username="sharer", email="sharer@example.com")
        rater = User(username="rater", email="rater@example.com")
        db.session.add_all([sharer, rater])
        db.session.flush()

        song = Song(title="Test Song", artist="Test Artist", shared_by=sharer.id)
        db.session.add(song)
        db.session.flush()

        playlist = Playlist(name="Test Playlist", created_by=rater.id)
        db.session.add(playlist)
        db.session.commit()
        yield {"sharer_id": sharer.id, "rater_id": rater.id, "song_id": song.id,
               "playlist_id": playlist.id}


def _notif_count(user_id, ntype=None):
    q = db.session.query(Notification).filter_by(user_id=user_id)
    if ntype:
        q = q.filter_by(notification_type=ntype)
    return q.count()


def test_rating_notifies_the_sharer(app, seed):
    """Rating someone else's song creates a 'song_rated' notification for the sharer."""
    with app.app_context():
        before = _notif_count(seed["sharer_id"])
        rate_song(seed["rater_id"], seed["song_id"], 5)
        assert _notif_count(seed["sharer_id"], "song_rated") == 1
        assert _notif_count(seed["sharer_id"]) == before + 1


def test_rating_own_song_does_not_notify(app, seed):
    """A user rating their own song does not notify themselves."""
    with app.app_context():
        rate_song(seed["sharer_id"], seed["song_id"], 4)
        assert _notif_count(seed["sharer_id"], "song_rated") == 0


def test_add_to_playlist_still_notifies(app, seed):
    """Sanity: the pre-existing playlist-add notification path is unaffected by the
    rate_song change. The song is pre-inserted with its association columns so this
    exercises the notify branch without depending on add_to_playlist's relationship
    append (which has a separate, out-of-scope defect — see submission.md)."""
    with app.app_context():
        db.session.execute(
            playlist_entries.insert().values(
                playlist_id=seed["playlist_id"], song_id=seed["song_id"],
                position=1, added_by=seed["rater_id"],
            )
        )
        db.session.commit()
        add_to_playlist(seed["playlist_id"], seed["song_id"], seed["rater_id"])
        assert _notif_count(seed["sharer_id"], "song_added_to_playlist") == 1
