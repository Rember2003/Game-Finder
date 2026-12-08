# Game Finder

A game recommendation website. Like and dislike Steam games, and it suggests
other games with similar genres and tags.

## Run it

You need Python 3.10 or newer. Nothing else needs to be installed.

```
python server.py
```

Then open **http://localhost:8000** in your browser. (On a Mac, use `python3`.)
`game.db` already contains the 2,000 most-reviewed Steam games, so the site
works right away. To stop the server, press `Ctrl+C`.

> Opening `Front-end/index.html` directly (double-clicking it, or Live Server)
> no longer works: the pages now get their data from `server.py`.

**VS Code:** File → Open Folder → `SE_Project`, open `server.py`, click ▶ (needs the Python extension).
**PyCharm:** right-click `server.py` → Run 'server'.

## Files

| File | What it does |
|---|---|
| `server.py` | Web server: serves `Front-end/` and the JSON API (endpoints listed at the top of the file) |
| `db.py` | All database reads and writes (accounts, games, likes, recommendations) |
| `schema.sql` | Table definitions |
| `import_steam.py` | Loads Steam games from `data/steam_games.json` into `game.db` |
| `seed.py` | Loads 8 placeholder games instead (for testing) |
| `test_db.py` | Unit tests for `db.py` (`python -m unittest test_db`) |
| `Front-end/` | The website (`js/api.js` calls the server, `js/app.js` has the pages) |

## Rebuild the database

```
del game.db            (Mac/Linux: rm game.db)
python import_steam.py               # all 2,000 games
python import_steam.py --limit 500   # or just the top 500
```

Re-running `import_steam.py` is safe: games already in the database are skipped.
Accounts and likes are stored in `game.db` too, so deleting it resets everything.

## How it works

- **Passwords** are hashed with PBKDF2 (salted) before they are stored.
- **Logins** use a session cookie. Sessions are kept in memory, so restarting
  the server logs everyone out.
- **"Your games" questions:** after signing up, people are asked for their
  favorite game and what they're playing right now (they can skip). Answers are
  stored in the `USER_GAME_STATUS` table, shown on the Profile page, and can be
  changed there any time. If you already have a `game.db`, the new table is added
  automatically the next time `server.py` starts.
- **Suggestions:** each game you haven't rated scores higher for every genre/tag
  it shares with games you liked, and lower for ones shared with games you
  disliked (see `generate_recommendations` in `db.py`). Your favorite and
  playing-now games count as likes and are never suggested back to you. With no
  likes or answers yet, you see the most popular games.
- **Popularity** for Steam games is their number of Steam reviews.
- **Cover images** load straight from Steam's image servers using the game's
  Steam app ID. If one can't load, a colored letter tile is shown instead.

## Data source and credit

Steam game data comes from
[lukeslp/steam-network-data](https://github.com/lukeslp/steam-network-data)
(CC-BY-4.0), which is derived from the
[FronkonGames Steam Games Dataset](https://huggingface.co/datasets/FronkonGames/steam-games-dataset)
(CC-BY-4.0). `data/steam_games.json` is a trimmed copy: the 2,000 most-reviewed
games, excluding games with adult-content labels. The dataset has no written
descriptions, so each game's description is generated from its developer,
release year, Steam rating and price. Only the release year is known, not the
full date. The data is a snapshot from early 2026 and isn't updated live.
