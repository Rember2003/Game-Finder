"""Loads real Steam games from data/steam_games.json into game.db.

Run it from PyCharm or VS Code (or: python import_steam.py).
Options:
  --limit N        import only the N most-reviewed games (default: all 2,000)
  --keep-samples   keep the 8 placeholder "Sample ..." games from seed.py

Safe to re-run: games that are already in the database are skipped.

Data: lukeslp/steam-network-data (CC-BY-4.0), derived from the
FronkonGames Steam Games Dataset (CC-BY-4.0). Credit both if you publish.
"""
import argparse
import json
from pathlib import Path

import db
from seed import SAMPLE_GAMES

DATA_FILE = Path(__file__).parent / "data" / "steam_games.json"


def store_url(app_id):
    return f"https://store.steampowered.com/app/{app_id}/"


def describe(game):
    """Short summary built from the data we have (the dataset has no descriptions)."""
    parts = []
    if game["developer"] and game["year"]:
        parts.append(f"By {game['developer']}, released {game['year']}.")
    elif game["developer"]:
        parts.append(f"By {game['developer']}.")
    if game["rating"] and game["positive_pct"] is not None:
        parts.append(f"Steam rating: {game['rating']} "
                     f"({game['positive_pct']}% of {game['reviews']:,} reviews positive).")
    if game["price"] == 0:
        parts.append("Free to play.")
    elif game["price"]:
        parts.append(f"Price: ${game['price']:.2f}.")
    return " ".join(parts) or None


def remove_sample_games(conn):
    titles = [t[0] for t in SAMPLE_GAMES]
    marks = ",".join("?" * len(titles))
    with conn:
        cur = conn.execute(f"DELETE FROM GAME WHERE developer_id IS NULL AND title IN ({marks})", titles)
    return cur.rowcount


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--keep-samples", action="store_true")
    args = parser.parse_args()

    games = json.loads(DATA_FILE.read_text(encoding="utf-8"))["games"]
    if args.limit:
        games = games[:args.limit]

    conn = db.connect()
    db.init_db(conn)
    if not args.keep_samples:
        removed = remove_sample_games(conn)
        if removed:
            print(f"Removed {removed} placeholder sample games.")

    existing = {r[0] for r in conn.execute("SELECT game_page_url FROM GAME WHERE game_page_url IS NOT NULL")}
    added = 0
    for g in games:
        url = store_url(g["app_id"])
        if url in existing:
            continue
        release = str(g["year"]) if g["year"] else None   # the dataset only has the year
        game_id = db.import_external_game(conn, g["title"][:150], describe(g), release,
                                          url, None, g["genres"] + g["tags"])
        with conn:   # popularity = number of Steam reviews
            conn.execute("UPDATE GAME SET popularity_score = ? WHERE game_id = ?", (g["reviews"], game_id))
        added += 1

    total = conn.execute("SELECT COUNT(*) FROM GAME").fetchone()[0]
    print(f"Imported {added} Steam games ({len(games) - added} already present). "
          f"game.db now has {total} games.")


if __name__ == "__main__":
    main()
