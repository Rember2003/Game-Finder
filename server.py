"""Web server for Game Finder: serves the Front-end folder and a JSON API on top of db.py.

Run it (PyCharm/VS Code ▶ button, or: python server.py), then open http://localhost:8000
Uses only Python's standard library, so there is nothing to install.

API (all JSON; the logged-in user is tracked with a session cookie)
  GET  /api/me                        current user or null
  POST /api/register                  {username, password, displayName, role, studio}
  POST /api/login                     {username, password}
  POST /api/logout
  POST /api/account                   {username, displayName}
  POST /api/become-developer          {studio}
  GET  /api/games?q=&limit=           search by title (most popular first)
  POST /api/games                     developer: add a game
  GET  /api/games/<id>                one game
  PUT  /api/games/<id>                developer: edit own game
  GET  /api/games/<id>/rating         1 = liked, -1 = disliked, 0 = neither
  POST /api/games/<id>/rate           {value: 1 | -1}; same value again removes it
  GET  /api/rated?value=1|-1          liked or disliked games
  GET  /api/recommendations           {games, fallback}
  GET  /api/my-games                  developer's own games
  GET  /api/my-answers                {favorite: game|null, playing: game|null}
  POST /api/my-answers                {favoriteId, playingId}; null clears an answer
"""
import hashlib
import hmac
import json
import os
import re
import secrets
from http import cookies
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import db

HERE = Path(__file__).parent
FRONT_END = HERE / "Front-end"
PORT = int(os.environ.get("PORT", 8000))
SESSIONS = {}            # session token -> user_id (in memory: restarting the server logs everyone out)
STEAM_APP = re.compile(r"^https://store\.steampowered\.com/app/(\d+)/")


# ------------------------------------------------------------------
# Passwords (PBKDF2 from the standard library)
# ------------------------------------------------------------------
def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return f"pbkdf2_sha256$200000${salt}${digest}"


def check_password(password, stored):
    try:
        _, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    test = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations)).hex()
    return hmac.compare_digest(test, digest)


# ------------------------------------------------------------------
# Shapes the front end expects
# ------------------------------------------------------------------
def user_json(row):
    return {"id": row["user_id"], "name": row["username"], "displayName": row["display_name"],
            "role": row["account_type"].lower(), "studio": row["studio_name"] or ""}


def game_json(conn, row):
    """Accepts any row with a game_id; loads the full game so every page gets the same fields."""
    g = db.get_game(conn, row["game_id"])
    m = STEAM_APP.match(g.get("game_page_url") or "")
    owner = None
    if g.get("developer_id"):
        r = conn.execute("SELECT username FROM USER WHERE user_id = ?", (g["developer_id"],)).fetchone()
        owner = r["username"] if r else None
    return {
        "id": g["game_id"], "title": g["title"], "genres": g.get("genres", []),
        "description": g.get("description") or "",
        "developer": g.get("developer_name") or "",   # imported Steam games: studio is in the description
        "pageUrl": g.get("game_page_url") or "", "downloadUrl": g.get("download_url") or "",
        "imageUrl": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{m.group(1)}/header.jpg" if m else "",
        "owner": owner,
    }


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------
# Request handler
# ------------------------------------------------------------------
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONT_END), **kwargs)

    def log_message(self, fmt, *args):   # quieter console: only log API calls
        if self.path.startswith("/api/"):
            super().log_message(fmt, *args)

    def do_GET(self):
        if self.path.startswith("/api/"):
            self.handle_api("GET")
        else:
            super().do_GET()

    def do_POST(self):
        self.handle_api("POST")

    def do_PUT(self):
        self.handle_api("PUT")

    # --- helpers ---
    def send_json(self, data, status=200, extra_headers=()):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra_headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
        except ValueError:
            raise ApiError("Invalid JSON.")
        return data if isinstance(data, dict) else {}

    def session_token(self):
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return jar["session"].value if "session" in jar else None

    def current_user(self, conn):
        user_id = SESSIONS.get(self.session_token())
        if user_id is None:
            return None
        row = conn.execute(
            "SELECT u.user_id, u.username, u.display_name, u.account_type, d.studio_name "
            "FROM USER u LEFT JOIN DEVELOPER_PROFILE d ON d.user_id = u.user_id "
            "WHERE u.user_id = ?", (user_id,)).fetchone()
        return row

    def require_user(self, conn, developer=False):
        u = self.current_user(conn)
        if u is None:
            raise ApiError("Please log in.", 401)
        if developer and u["account_type"] != "Developer":
            raise ApiError("Only developer accounts can do that.", 403)
        return u

    def start_session(self, user_id):
        token = secrets.token_urlsafe(32)
        SESSIONS[token] = user_id
        return [("Set-Cookie", f"session={token}; HttpOnly; SameSite=Lax; Path=/")]

    # --- routing ---
    def handle_api(self, method):
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        conn = db.connect()
        try:
            result = self.route(conn, method, url.path, query)
            data, headers = result if isinstance(result, tuple) else (result, ())
            self.send_json(data, extra_headers=headers)
        except ApiError as e:
            self.send_json({"error": str(e)}, e.status)
        except db.DbError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:   # unexpected bug: log it, don't leak details
            self.log_error("Server error: %r", e)
            self.send_json({"error": "Something went wrong on the server."}, 500)
        finally:
            conn.close()

    def route(self, conn, method, path, q):
        m = re.fullmatch(r"/api/games/(\d+)(/rating|/rate)?", path)
        if m:
            game_id, sub = int(m.group(1)), m.group(2)
            if sub == "/rating" and method == "GET":
                return self.get_rating(conn, game_id)
            if sub == "/rate" and method == "POST":
                return self.rate(conn, game_id)
            if sub is None and method == "GET":
                self.require_user(conn)
                g = db.get_game(conn, game_id)
                return game_json(conn, g) if g else None
            if sub is None and method == "PUT":
                return self.save_game(conn, game_id)

        handlers = {
            ("GET", "/api/me"): lambda: (lambda u: user_json(u) if u else None)(self.current_user(conn)),
            ("POST", "/api/register"): lambda: self.register(conn),
            ("POST", "/api/login"): lambda: self.login(conn),
            ("POST", "/api/logout"): self.logout,
            ("POST", "/api/account"): lambda: self.update_account(conn),
            ("POST", "/api/become-developer"): lambda: self.become_developer(conn),
            ("GET", "/api/games"): lambda: self.list_games(conn, q),
            ("POST", "/api/games"): lambda: self.save_game(conn, None),
            ("GET", "/api/rated"): lambda: self.rated(conn, q),
            ("GET", "/api/recommendations"): lambda: self.recommendations(conn),
            ("GET", "/api/my-games"): lambda: self.my_games(conn),
            ("GET", "/api/my-answers"): lambda: self.get_answers(conn),
            ("POST", "/api/my-answers"): lambda: self.save_answers(conn),
        }
        handler = handlers.get((method, path))
        if handler is None:
            raise ApiError("Not found.", 404)
        return handler()

    # --- accounts ---
    def register(self, conn):
        d = self.body()
        password = d.get("password") or ""
        if len(password) < 4:
            raise ApiError("Password must be at least 4 characters.")
        if d.get("role") == "developer":
            user_id = db.add_developer_account(conn, d.get("username"), hash_password(password),
                                               d.get("displayName"), d.get("studio"))
        else:
            user_id = db.add_gamer_account(conn, d.get("username"), hash_password(password), d.get("displayName"))
        return None, self.start_session(user_id)

    def login(self, conn):
        d = self.body()
        user = db.get_user_by_username(conn, d.get("username"))
        if not user or not check_password(d.get("password") or "", user["password_hash"]):
            raise ApiError("Incorrect username or password.", 401)
        return None, self.start_session(user["user_id"])

    def logout(self):
        SESSIONS.pop(self.session_token(), None)
        return None, [("Set-Cookie", "session=; Max-Age=0; Path=/")]

    def update_account(self, conn):
        u, d = self.require_user(conn), self.body()
        if not (d.get("username") or "").strip() or not (d.get("displayName") or "").strip():
            raise ApiError("Username and display name are required.")
        db.update_user_profile(conn, u["user_id"], d.get("username"), d.get("displayName"))
        return None

    def become_developer(self, conn):
        u, d = self.require_user(conn), self.body()
        db.upgrade_to_developer(conn, u["user_id"], d.get("studio"))
        return None

    # --- games ---
    def list_games(self, conn, q):
        self.require_user(conn)
        limit = min(int(q.get("limit") or 60), 200)
        games = db.search_games(conn, title=q.get("q"))[:limit]
        return [game_json(conn, g) for g in games]

    def save_game(self, conn, game_id):
        u, d = self.require_user(conn, developer=True), self.body()
        genres = d.get("genres") or []
        if not genres:
            raise ApiError("Add at least one genre.")
        for key in ("pageUrl", "downloadUrl"):
            if d.get(key) and not re.match(r"^https?://", d[key]):
                raise ApiError("Links must start with http:// or https://")
        fields = dict(title=d.get("title"), description=d.get("description") or "",
                      game_page_url=d.get("pageUrl") or None, download_url=d.get("downloadUrl") or None,
                      genre_names=genres)
        if game_id is None:
            game_id = db.add_game(conn, u["user_id"], **fields)
        else:
            db.update_game(conn, game_id, u["user_id"], **fields)
        return {"id": game_id}

    def my_games(self, conn):
        u = self.require_user(conn, developer=True)
        return [game_json(conn, g) for g in db.get_games_by_developer(conn, u["user_id"])]

    # --- likes / dislikes ---
    def get_rating(self, conn, game_id):
        u = self.require_user(conn)
        r = conn.execute("SELECT preference FROM USER_GAME_PREFERENCE WHERE user_id = ? AND game_id = ?",
                         (u["user_id"], game_id)).fetchone()
        return {"Like": 1, "Dislike": -1}.get(r["preference"], 0) if r else 0

    def rate(self, conn, game_id):
        u, value = self.require_user(conn), self.body().get("value")
        if value not in (1, -1):
            raise ApiError("value must be 1 or -1.")
        if self.get_rating(conn, game_id) == value:      # clicking the same button again clears it
            db.remove_game_preference(conn, u["user_id"], game_id)
            return 0
        (db.like_game if value == 1 else db.dislike_game)(conn, u["user_id"], game_id)
        return value

    def rated(self, conn, q):
        u = self.require_user(conn)
        pref = {"1": "Like", "-1": "Dislike"}.get(q.get("value"))
        if pref is None:
            raise ApiError("value must be 1 or -1.")
        return [game_json(conn, g) for g in db.get_user_preferences(conn, u["user_id"], pref)]

    def recommendations(self, conn):
        u = self.require_user(conn)
        db.generate_recommendations(conn, u["user_id"], 24)
        games = [game_json(conn, g) for g in db.get_recommendations(conn, u["user_id"], 24)]
        return {"games": games, "fallback": not db.has_taste_data(conn, u["user_id"])}

    # --- "Your games" answers ---
    def get_answers(self, conn):
        u = self.require_user(conn)
        answers = db.get_game_statuses(conn, u["user_id"])
        return {key: game_json(conn, answers[status]) if answers[status] else None
                for key, status in (("favorite", "Favorite"), ("playing", "Playing"))}

    def save_answers(self, conn):
        u, d = self.require_user(conn), self.body()
        for key, status in (("favoriteId", "Favorite"), ("playingId", "Playing")):
            game_id = d.get(key)
            if game_id is not None and (not isinstance(game_id, int) or isinstance(game_id, bool)):
                raise ApiError(f"{key} must be a game id or null.")
            db.set_game_status(conn, u["user_id"], status, game_id)
        return self.get_answers(conn)


def main():
    conn = db.connect()
    db.init_db(conn)
    count = conn.execute("SELECT COUNT(*) FROM GAME").fetchone()[0]
    conn.close()
    if count == 0:
        print("game.db has no games yet. Run import_steam.py (real Steam games) or seed.py (samples) first.")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Game Finder running at http://localhost:{PORT}  ({count} games)  - press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
