"""Builds game.db next to this file and loads placeholder games.
Run it from PyCharm (right-click seed.py, Run 'seed'). Safe to re-run:
it does nothing if games already exist."""
import db

SAMPLE_GAMES = [
    # title, description, release date, genres, starting popularity
    ("Sample Quest",      "Placeholder description for an RPG.",           "2021-04-12", "RPG, Adventure",       80),
    ("Sample Racer",      "Placeholder description for a racing game.",    "2020-09-03", "Racing, Arcade",       55),
    ("Sample Puzzle",     "Placeholder description for a puzzle game.",    "2022-01-20", "Puzzle, Indie",        40),
    ("Sample Shooter",    "Placeholder description for a shooter.",        "2019-11-08", "FPS, Action",          95),
    ("Sample Farm",       "Placeholder description for a farming game.",   "2022-03-10", "Simulation, Indie",    60),
    ("Sample Dungeon",    "Placeholder description for a dungeon crawler.", "2023-05-01", "RPG, Roguelike",      70),
    ("Sample Platformer", "Placeholder description for a platformer.",     "2018-06-15", "Platformer, Indie",    35),
    ("Sample Strategy",   "Placeholder description for a strategy game.",  "2021-10-27", "Strategy, Puzzle",     50),
]


def main():
    conn = db.connect()
    db.init_db(conn)
    if conn.execute("SELECT COUNT(*) FROM GAME").fetchone()[0]:
        print("game.db already has games; nothing to do.")
        return
    for title, desc, released, genres, popularity in SAMPLE_GAMES:
        game_id = db.import_external_game(conn, title, desc, released, None, None, genres)
        with conn:
            conn.execute("UPDATE GAME SET popularity_score = ? WHERE game_id = ?", (popularity, game_id))
    print(f"Loaded {len(SAMPLE_GAMES)} sample games into {db.DB_PATH}")


if __name__ == "__main__":
    main()
