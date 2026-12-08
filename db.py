"""
SQLite data layer for the Game Recommendation System.

Ported from the MySQL stored procedures (scripts 01-03). Each sp_xxx
procedure is now a function with the same name minus the "sp_" prefix.

Conventions
  * Every function takes an open connection first:  conn = db.connect()
  * Broken rules (bad input, not found, not allowed) raise DbError. The
    message is the same text the stored procedure used and is safe to show.
  * Update functions treat None as "leave unchanged", like the procedures.
  * Read functions return dicts / lists of dicts (JSON-friendly). Genres
    come back as a list, e.g. ["Action", "RPG"], not a comma string.
  * Passwords must be hashed (e.g. bcrypt) BEFORE calling these functions.
"""
import sqlite3
from pathlib import Path

HERE = Path(__file__).parent
DB_PATH = HERE / "game.db"
SCHEMA_PATH = HERE / "schema.sql"


class DbError(Exception):
    """A rule was broken. The message is safe to show to the user."""


# ------------------------------------------------------------------
# Connection helpers
# ------------------------------------------------------------------
def connect(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")   # needed for cascades to work
    return conn


def init_db(conn):
    """Create all tables (safe to run more than once)."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


# ------------------------------------------------------------------
# Small internal helpers
# ------------------------------------------------------------------
def _clean(value):
    """Trimmed text, or None if the value is None or blank."""
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _require(value, message, max_len=None, too_long=None):
    value = _clean(value)
    if value is None:
        raise DbError(message)
    if max_len and len(value) > max_len:
        raise DbError(too_long or f"Must be {max_len} characters or fewer.")
    return value


def _parse_genres(genre_names):
    """Accepts a list or a comma-separated string; returns unique names."""
    if genre_names is None:
        return []
    if isinstance(genre_names, str):
        genre_names = genre_names.split(",")
    seen, names = set(), []
    for raw in genre_names:
        name = _clean(raw)
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names


def _exists(conn, table, column, value):
    return conn.execute(f"SELECT 1 FROM {table} WHERE {column} = ?", (value,)).fetchone() is not None


def _username_taken(conn, username, exclude_user_id=None):
    row = conn.execute("SELECT user_id FROM USER WHERE username = ?", (username,)).fetchone()
    return row is not None and row["user_id"] != exclude_user_id


def _find_or_create_genre(conn, name):
    row = conn.execute("SELECT genre_id FROM GENRE WHERE name = ?", (name,)).fetchone()
    if row:
        return row["genre_id"]
    return conn.execute("INSERT INTO GENRE (name) VALUES (?)", (name,)).lastrowid


def _set_genres(conn, game_id, genre_names):
    """Make the game's genres exactly this list (no commit; caller's transaction)."""
    conn.execute("DELETE FROM GAME_GENRE WHERE game_id = ?", (game_id,))
    for name in _parse_genres(genre_names):
        conn.execute("INSERT OR IGNORE INTO GAME_GENRE (game_id, genre_id) VALUES (?, ?)",
                     (game_id, _find_or_create_genre(conn, name)))


def _with_genres(conn, rows):
    """Turn rows into dicts and add a 'genres' list to each."""
    games = [dict(r) for r in rows]
    if not games:
        return games
    ids = [g["game_id"] for g in games]
    by_game = {i: [] for i in ids}
    marks = ",".join("?" * len(ids))
    for r in conn.execute(
            f"SELECT gg.game_id, ge.name FROM GAME_GENRE gg "
            f"JOIN GENRE ge ON ge.genre_id = gg.genre_id "
            f"WHERE gg.game_id IN ({marks}) ORDER BY ge.name", ids):
        by_game[r["game_id"]].append(r["name"])
    for g in games:
        g["genres"] = by_game[g["game_id"]]
    return games


# ==================================================================
# USER PROFILE  (script 01)
# ==================================================================
def add_gamer_account(conn, username, password_hash, display_name):
    """Creates a Gamer. Returns the new user_id."""
    username = _require(username, "Username is required.", 30, "Username must be 30 characters or fewer.")
    if not password_hash:
        raise DbError("Password hash is required.")
    display_name = _require(display_name, "Display name is required.", 50, "Display name must be 50 characters or fewer.")
    if _username_taken(conn, username):
        raise DbError("Username is already taken.")
    with conn:
        return conn.execute(
            "INSERT INTO USER (username, password_hash, account_type, display_name) "
            "VALUES (?, ?, 'Gamer', ?)", (username, password_hash, display_name)).lastrowid


def add_developer_account(conn, username, password_hash, display_name,
                          studio_name, website_url=None, bio=None):
    """Creates the USER and DEVELOPER_PROFILE together. Returns the new user_id."""
    username = _require(username, "Username is required.", 30, "Username must be 30 characters or fewer.")
    if not password_hash:
        raise DbError("Password hash is required.")
    display_name = _require(display_name, "Display name is required.", 50, "Display name must be 50 characters or fewer.")
    studio_name = _require(studio_name, "Studio name is required.", 100, "Studio name must be 100 characters or fewer.")
    if _username_taken(conn, username):
        raise DbError("Username is already taken.")
    with conn:   # both inserts succeed or neither does
        user_id = conn.execute(
            "INSERT INTO USER (username, password_hash, account_type, display_name) "
            "VALUES (?, ?, 'Developer', ?)", (username, password_hash, display_name)).lastrowid
        conn.execute("INSERT INTO DEVELOPER_PROFILE (user_id, studio_name, website_url, bio) "
                     "VALUES (?, ?, ?, ?)", (user_id, studio_name, website_url, bio))
    return user_id


def remove_user_account(conn, user_id):
    """Deletes the account. A developer's games are kept (developer_id -> NULL).
    Returns how many games lost their developer, so the UI can warn about it."""
    if not _exists(conn, "USER", "user_id", user_id):
        raise DbError("User not found.")
    orphaned = conn.execute("SELECT COUNT(*) FROM GAME WHERE developer_id = ?", (user_id,)).fetchone()[0]
    with conn:
        conn.execute("DELETE FROM USER WHERE user_id = ?", (user_id,))
    return orphaned


def upgrade_to_developer(conn, user_id, studio_name, website_url=None, bio=None):
    """Turns an existing Gamer into a Developer."""
    row = conn.execute("SELECT account_type FROM USER WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        raise DbError("User not found.")
    if row["account_type"] == "Developer":
        raise DbError("User is already a developer.")
    studio_name = _require(studio_name, "Studio name is required.", 100, "Studio name must be 100 characters or fewer.")
    with conn:
        conn.execute("INSERT INTO DEVELOPER_PROFILE (user_id, studio_name, website_url, bio) "
                     "VALUES (?, ?, ?, ?)", (user_id, studio_name, website_url, bio))
        conn.execute("UPDATE USER SET account_type = 'Developer' WHERE user_id = ?", (user_id,))


def update_user_profile(conn, user_id, username=None, display_name=None):
    if not _exists(conn, "USER", "user_id", user_id):
        raise DbError("User not found.")
    username = _clean(username)
    display_name = _clean(display_name)
    if username is not None:
        if len(username) > 30:
            raise DbError("Username must be 30 characters or fewer.")
        if _username_taken(conn, username, exclude_user_id=user_id):
            raise DbError("Username is already taken.")
    if display_name is not None and len(display_name) > 50:
        raise DbError("Display name must be 50 characters or fewer.")
    with conn:
        conn.execute("UPDATE USER SET username = COALESCE(?, username), "
                     "display_name = COALESCE(?, display_name) WHERE user_id = ?",
                     (username, display_name, user_id))


def update_developer_profile(conn, user_id, studio_name=None, website_url=None, bio=None):
    if not _exists(conn, "DEVELOPER_PROFILE", "user_id", user_id):
        raise DbError("Developer profile not found.")
    studio_name = _clean(studio_name)
    if studio_name is not None and len(studio_name) > 100:
        raise DbError("Studio name must be 100 characters or fewer.")
    with conn:
        conn.execute("UPDATE DEVELOPER_PROFILE SET studio_name = COALESCE(?, studio_name), "
                     "website_url = COALESCE(?, website_url), bio = COALESCE(?, bio) "
                     "WHERE user_id = ?", (studio_name, website_url, bio, user_id))


def change_password(conn, user_id, new_password_hash):
    if not new_password_hash:
        raise DbError("Password hash is required.")
    if not _exists(conn, "USER", "user_id", user_id):
        raise DbError("User not found.")
    with conn:
        conn.execute("UPDATE USER SET password_hash = ? WHERE user_id = ?", (new_password_hash, user_id))


def get_user_by_username(conn, username):
    """Account plus developer details (if any), or None. The caller verifies the hash."""
    row = conn.execute(
        "SELECT u.user_id, u.username, u.password_hash, u.account_type, u.display_name, "
        "u.created_at, d.studio_name, d.website_url, d.bio, d.became_dev_at "
        "FROM USER u LEFT JOIN DEVELOPER_PROFILE d ON d.user_id = u.user_id "
        "WHERE u.username = ?", (_clean(username) or "",)).fetchone()
    return dict(row) if row else None


# ==================================================================
# LIKES / DISLIKES  (script 02)
# ==================================================================
def _set_game_preference(conn, user_id, game_id, preference):
    if preference not in ("Like", "Dislike"):
        raise DbError("Preference must be 'Like' or 'Dislike'.")
    if not _exists(conn, "USER", "user_id", user_id):
        raise DbError("User not found.")
    if not _exists(conn, "GAME", "game_id", game_id):
        raise DbError("Game not found.")
    with conn:   # flipping Like <-> Dislike updates the one row; added_at changes only on a flip
        conn.execute(
            "INSERT INTO USER_GAME_PREFERENCE (user_id, game_id, preference) VALUES (?, ?, ?) "
            "ON CONFLICT (user_id, game_id) DO UPDATE SET "
            "added_at = CASE WHEN preference <> excluded.preference THEN CURRENT_TIMESTAMP ELSE added_at END, "
            "preference = excluded.preference", (user_id, game_id, preference))


def like_game(conn, user_id, game_id):
    _set_game_preference(conn, user_id, game_id, "Like")


def dislike_game(conn, user_id, game_id):
    _set_game_preference(conn, user_id, game_id, "Dislike")


def remove_game_preference(conn, user_id, game_id):
    """Removes the user's like OR dislike for the game."""
    with conn:
        cur = conn.execute("DELETE FROM USER_GAME_PREFERENCE WHERE user_id = ? AND game_id = ?",
                           (user_id, game_id))
    if cur.rowcount == 0:
        raise DbError("No like or dislike exists for that user and game.")


def get_user_preferences(conn, user_id, preference=None):
    """preference: 'Like', 'Dislike' or None for both. Newest first."""
    if preference not in (None, "Like", "Dislike"):
        raise DbError("Preference must be 'Like', 'Dislike' or None.")
    rows = conn.execute(
        "SELECT g.game_id, g.title, g.release_date, g.popularity_score, p.preference, p.added_at "
        "FROM USER_GAME_PREFERENCE p JOIN GAME g ON g.game_id = p.game_id "
        "WHERE p.user_id = ? AND (? IS NULL OR p.preference = ?) "
        "ORDER BY p.added_at DESC, g.title", (user_id, preference, preference)).fetchall()
    return _with_genres(conn, rows)


# ==================================================================
# "YOUR GAMES" ANSWERS: favorite game / playing now
# ==================================================================
GAME_STATUSES = ("Favorite", "Playing")


def set_game_status(conn, user_id, status, game_id):
    """Sets the user's 'Favorite' or 'Playing' game. game_id=None clears the answer."""
    if status not in GAME_STATUSES:
        raise DbError("Status must be 'Favorite' or 'Playing'.")
    if not _exists(conn, "USER", "user_id", user_id):
        raise DbError("User not found.")
    with conn:
        if game_id is None:
            conn.execute("DELETE FROM USER_GAME_STATUS WHERE user_id = ? AND status = ?", (user_id, status))
            return
        if not _exists(conn, "GAME", "game_id", game_id):
            raise DbError("Game not found.")
        conn.execute(
            "INSERT INTO USER_GAME_STATUS (user_id, status, game_id) VALUES (?, ?, ?) "
            "ON CONFLICT (user_id, status) DO UPDATE SET game_id = excluded.game_id, set_at = CURRENT_TIMESTAMP",
            (user_id, status, game_id))


def get_game_statuses(conn, user_id):
    """{'Favorite': game dict or None, 'Playing': game dict or None}."""
    answers = dict.fromkeys(GAME_STATUSES)
    for r in conn.execute("SELECT status, game_id FROM USER_GAME_STATUS WHERE user_id = ?", (user_id,)):
        answers[r["status"]] = get_game(conn, r["game_id"])
    return answers


def has_taste_data(conn, user_id):
    """True once the user has liked a game or answered a "Your games" question."""
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM USER_GAME_PREFERENCE WHERE user_id = :u AND preference = 'Like') "
        "    OR EXISTS (SELECT 1 FROM USER_GAME_STATUS WHERE user_id = :u)", {"u": user_id}).fetchone()[0] == 1


# ==================================================================
# GAMES  (script 03)
# ==================================================================
def add_game(conn, developer_id, title, description=None, release_date=None,
             game_page_url=None, download_url=None, genre_names=None):
    """developer_id: an existing developer, or None for an imported game.
    genre_names (list or comma string) is new: genres are found or created.
    Returns the new game_id."""
    title = _require(title, "Game title is required.", 150, "Game title must be 150 characters or fewer.")
    if developer_id is not None and not _exists(conn, "DEVELOPER_PROFILE", "user_id", developer_id):
        raise DbError("Developer profile not found.")
    with conn:
        game_id = conn.execute(
            "INSERT INTO GAME (developer_id, title, description, release_date, game_page_url, download_url) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (developer_id, title, description, release_date, game_page_url, download_url)).lastrowid
        _set_genres(conn, game_id, genre_names)
    return game_id


def import_external_game(conn, title, description, release_date, game_page_url,
                         download_url, genre_names):
    """Adds a game from the external database (no developer). Returns game_id."""
    return add_game(conn, None, title, description, release_date,
                    game_page_url, download_url, genre_names)


def _check_owner(conn, game_id, acting_user_id, action):
    row = conn.execute("SELECT developer_id FROM GAME WHERE game_id = ?", (game_id,)).fetchone()
    if row is None:
        raise DbError("Game not found.")
    # IMPORTANT: imported games have developer_id None, so acting_user_id=None
    # passes. Never let user input decide a None here; only admin/import code.
    if row["developer_id"] != acting_user_id:
        raise DbError(f"You can only {action} your own games.")


def update_game(conn, game_id, acting_user_id, title=None, description=None,
                release_date=None, game_page_url=None, download_url=None, genre_names=None):
    """None leaves a column unchanged. genre_names (new): None leaves genres
    alone; a list/string REPLACES the game's genres."""
    _check_owner(conn, game_id, acting_user_id, "edit")
    title = _clean(title)
    if title is not None and len(title) > 150:
        raise DbError("Game title must be 150 characters or fewer.")
    with conn:
        conn.execute(
            "UPDATE GAME SET title = COALESCE(?, title), description = COALESCE(?, description), "
            "release_date = COALESCE(?, release_date), game_page_url = COALESCE(?, game_page_url), "
            "download_url = COALESCE(?, download_url), updated_at = CURRENT_TIMESTAMP "
            "WHERE game_id = ?",
            (title, description, release_date, game_page_url, download_url, game_id))
        if genre_names is not None:
            _set_genres(conn, game_id, genre_names)


def remove_game(conn, game_id, acting_user_id):
    """Genre links, preferences and recommendations go too (cascades)."""
    _check_owner(conn, game_id, acting_user_id, "remove")
    with conn:
        conn.execute("DELETE FROM GAME WHERE game_id = ?", (game_id,))


def get_game(conn, game_id):
    """NEW: one game with genres and developer details, or None."""
    row = conn.execute(
        "SELECT g.game_id, g.title, g.description, g.release_date, g.game_page_url, "
        "g.download_url, g.popularity_score, g.developer_id, d.studio_name AS developer_name "
        "FROM GAME g LEFT JOIN DEVELOPER_PROFILE d ON d.user_id = g.developer_id "
        "WHERE g.game_id = ?", (game_id,)).fetchone()
    return _with_genres(conn, [row])[0] if row else None


def get_games_by_developer(conn, developer_id):
    """NEW: a developer's games (for the My games page)."""
    rows = conn.execute(
        "SELECT game_id, title, description, release_date, game_page_url, download_url, popularity_score "
        "FROM GAME WHERE developer_id = ? ORDER BY title", (developer_id,)).fetchall()
    return _with_genres(conn, rows)


# ==================================================================
# GENRES
# ==================================================================
def add_genre(conn, name):
    name = _require(name, "Genre name is required.", 50, "Genre name must be 50 characters or fewer.")
    if _exists(conn, "GENRE", "name", name):
        raise DbError("Genre already exists.")
    with conn:
        return conn.execute("INSERT INTO GENRE (name) VALUES (?)", (name,)).lastrowid


def list_genres(conn):
    """NEW: all genres, A to Z (for filters)."""
    return [dict(r) for r in conn.execute("SELECT genre_id, name FROM GENRE ORDER BY name")]


def assign_genre_to_game(conn, game_id, genre_id):
    """Safe to call twice."""
    if not _exists(conn, "GAME", "game_id", game_id):
        raise DbError("Game not found.")
    if not _exists(conn, "GENRE", "genre_id", genre_id):
        raise DbError("Genre not found.")
    with conn:
        conn.execute("INSERT OR IGNORE INTO GAME_GENRE (game_id, genre_id) VALUES (?, ?)", (game_id, genre_id))


def remove_genre_from_game(conn, game_id, genre_id):
    with conn:
        cur = conn.execute("DELETE FROM GAME_GENRE WHERE game_id = ? AND genre_id = ?", (game_id, genre_id))
    if cur.rowcount == 0:
        raise DbError("That genre is not assigned to that game.")


# ==================================================================
# SEARCH
# ==================================================================
def search_games(conn, title=None, genre_id=None, released_from=None, released_to=None):
    """Every filter is optional. Sorted by popularity, then title."""
    rows = conn.execute(
        "SELECT g.game_id, g.title, g.description, g.release_date, g.popularity_score, "
        "g.game_page_url, g.download_url FROM GAME g "
        "WHERE (:title IS NULL OR g.title LIKE '%' || :title || '%') "
        "AND (:genre_id IS NULL OR EXISTS (SELECT 1 FROM GAME_GENRE x "
        "     WHERE x.game_id = g.game_id AND x.genre_id = :genre_id)) "
        "AND (:released_from IS NULL OR g.release_date >= :released_from) "
        "AND (:released_to IS NULL OR g.release_date <= :released_to) "
        "ORDER BY g.popularity_score DESC, g.title",
        {"title": _clean(title), "genre_id": genre_id,
         "released_from": released_from, "released_to": released_to}).fetchall()
    return _with_genres(conn, rows)


# ==================================================================
# RECOMMENDATIONS
# ==================================================================
# For each game the user has NOT rated, count how many of its genres appear
# in games the user liked / disliked. raw_score is divided by the game's
# genre count (COUNT(*) = rows per game in GAME_GENRE).
# The user's favorite and playing-now games count as liked games, and are
# never suggested back to them.
_SCORING_SQL = """
SELECT gg.game_id, g.popularity_score,
       100.0 * (SUM(lg.genre_id IS NOT NULL) - 0.5 * SUM(dg.genre_id IS NOT NULL)) / COUNT(*) AS raw_score
FROM GAME_GENRE gg
JOIN GAME g ON g.game_id = gg.game_id
LEFT JOIN (SELECT DISTINCT x.genre_id FROM GAME_GENRE x
           WHERE x.game_id IN (SELECT game_id FROM USER_GAME_PREFERENCE
                               WHERE user_id = :u AND preference = 'Like'
                               UNION
                               SELECT game_id FROM USER_GAME_STATUS WHERE user_id = :u)) lg
       ON lg.genre_id = gg.genre_id
LEFT JOIN (SELECT DISTINCT x.genre_id FROM USER_GAME_PREFERENCE p
           JOIN GAME_GENRE x ON x.game_id = p.game_id
           WHERE p.user_id = :u AND p.preference = 'Dislike') dg ON dg.genre_id = gg.genre_id
WHERE NOT EXISTS (SELECT 1 FROM USER_GAME_PREFERENCE up WHERE up.user_id = :u AND up.game_id = gg.game_id)
  AND NOT EXISTS (SELECT 1 FROM USER_GAME_STATUS us WHERE us.user_id = :u AND us.game_id = gg.game_id)
GROUP BY gg.game_id, g.popularity_score
"""


def generate_recommendations(conn, user_id, limit=20):
    """Replaces the user's recommendations with a fresh top-N list.
    match_score = 100 * (liked_hits - 0.5 * disliked_hits) / genres_on_game,
    clamped to 0..100; zero scores are skipped. Favorite / playing-now games
    count as likes. Cold start (no likes or answers): the most popular
    unrated games, scored relative to the top game.
    Returns how many rows were written."""
    limit = limit if limit and limit > 0 else 20
    if not _exists(conn, "USER", "user_id", user_id):
        raise DbError("User not found.")
    with conn:
        conn.execute("DELETE FROM RECOMMENDATION WHERE user_id = ?", (user_id,))
        if has_taste_data(conn, user_id):
            scored = []
            for r in conn.execute(_SCORING_SQL, {"u": user_id}):
                score = max(0.0, min(100.0, round(r["raw_score"], 2)))
                if score > 0:
                    scored.append((score, r["popularity_score"], r["game_id"]))
            scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
            picks = [(user_id, gid, score) for score, _, gid in scored[:limit]]
        else:
            max_pop = conn.execute("SELECT COALESCE(MAX(popularity_score), 0) FROM GAME").fetchone()[0]
            rows = conn.execute(
                "SELECT g.game_id, g.popularity_score FROM GAME g "
                "WHERE NOT EXISTS (SELECT 1 FROM USER_GAME_PREFERENCE up "
                "                  WHERE up.user_id = ? AND up.game_id = g.game_id) "
                "ORDER BY g.popularity_score DESC, g.game_id LIMIT ?", (user_id, limit)).fetchall()
            picks = [(user_id, r["game_id"],
                      round(100.0 * r["popularity_score"] / max_pop, 2) if max_pop else 0.0)
                     for r in rows]
        conn.executemany("INSERT INTO RECOMMENDATION (user_id, game_id, match_score) VALUES (?, ?, ?)", picks)
    return len(picks)


def get_recommendations(conn, user_id, limit=20):
    """The user's stored recommendations, best match first."""
    limit = limit if limit and limit > 0 else 20
    rows = conn.execute(
        "SELECT r.game_id, g.title, g.description, g.game_page_url, g.download_url, "
        "r.match_score, r.generated_at FROM RECOMMENDATION r JOIN GAME g ON g.game_id = r.game_id "
        "WHERE r.user_id = ? ORDER BY r.match_score DESC, g.popularity_score DESC, g.game_id LIMIT ?",
        (user_id, limit)).fetchall()
    return _with_genres(conn, rows)


def clear_recommendations(conn, user_id):
    with conn:
        conn.execute("DELETE FROM RECOMMENDATION WHERE user_id = ?", (user_id,))


# ==================================================================
# MAINTENANCE
# ==================================================================
def recalculate_popularity(conn, game_id=None):
    """popularity_score = likes - dislikes, never below 0. game_id=None means
    every game. WARNING: overwrites popularity values that came with imported games."""
    with conn:
        conn.execute(
            "UPDATE GAME SET popularity_score = MAX(0, COALESCE(("
            "  SELECT SUM(CASE p.preference WHEN 'Like' THEN 1 ELSE -1 END) "
            "  FROM USER_GAME_PREFERENCE p WHERE p.game_id = GAME.game_id), 0)) "
            "WHERE (? IS NULL OR game_id = ?)", (game_id, game_id))
