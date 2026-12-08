-- ============================================================
-- Game Recommendation System - SQLite schema
-- Ported from game_recommendation_schema.sql (MySQL).
-- Same tables and relationships. Differences from the MySQL version:
--   * No CREATE DATABASE / USE: the .db file IS the database.
--   * ENUM columns became TEXT + CHECK.
--   * SQLite does not enforce VARCHAR(n) lengths, so length CHECKs were added.
--   * Usernames and genre names use COLLATE NOCASE so "Alice" and "alice"
--     count as the same name (MySQL's default collation did this too).
--   * GAME.updated_at has no ON UPDATE; db.py sets it on every update.
--   * Foreign keys are only enforced when each connection runs
--     PRAGMA foreign_keys = ON (db.connect() does this).
-- ============================================================

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS USER (
  user_id        INTEGER PRIMARY KEY AUTOINCREMENT,
  username       TEXT NOT NULL COLLATE NOCASE UNIQUE
                 CHECK (length(username) BETWEEN 1 AND 30),
  password_hash  TEXT NOT NULL,
  account_type   TEXT NOT NULL DEFAULT 'Gamer'
                 CHECK (account_type IN ('Gamer', 'Developer')),
  display_name   TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 50),
  created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 1:0..1 extension of USER ("upgrades to").
CREATE TABLE IF NOT EXISTS DEVELOPER_PROFILE (
  user_id        INTEGER PRIMARY KEY,
  studio_name    TEXT NOT NULL CHECK (length(studio_name) BETWEEN 1 AND 100),
  website_url    TEXT NULL CHECK (website_url IS NULL OR length(website_url) <= 255),
  bio            TEXT NULL,
  became_dev_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES USER (user_id)
    ON DELETE CASCADE ON UPDATE CASCADE
);

-- developer_id is NULL for imported games. If a developer is removed,
-- their games are kept (developer_id -> NULL).
CREATE TABLE IF NOT EXISTS GAME (
  game_id           INTEGER PRIMARY KEY AUTOINCREMENT,
  developer_id      INTEGER NULL,
  title             TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 150),
  description       TEXT NULL,
  release_date      TEXT NULL,            -- 'YYYY-MM-DD'
  game_page_url     TEXT NULL CHECK (game_page_url IS NULL OR length(game_page_url) <= 255),
  download_url      TEXT NULL CHECK (download_url IS NULL OR length(download_url) <= 255),
  popularity_score  INTEGER NOT NULL DEFAULT 0 CHECK (popularity_score >= 0),
  updated_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (developer_id) REFERENCES DEVELOPER_PROFILE (user_id)
    ON DELETE SET NULL ON UPDATE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_game_title ON GAME (title);
CREATE INDEX IF NOT EXISTS idx_game_popularity ON GAME (popularity_score);
CREATE INDEX IF NOT EXISTS idx_game_developer ON GAME (developer_id);

CREATE TABLE IF NOT EXISTS GENRE (
  genre_id  INTEGER PRIMARY KEY AUTOINCREMENT,
  name      TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(name) BETWEEN 1 AND 50)
);

-- Many-to-many link between GAME and GENRE.
CREATE TABLE IF NOT EXISTS GAME_GENRE (
  game_id   INTEGER NOT NULL,
  genre_id  INTEGER NOT NULL,
  PRIMARY KEY (game_id, genre_id),
  FOREIGN KEY (game_id)  REFERENCES GAME (game_id)   ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (genre_id) REFERENCES GENRE (genre_id) ON DELETE CASCADE ON UPDATE CASCADE
);

-- One row per user+game, so a game can't be both liked and disliked.
CREATE TABLE IF NOT EXISTS USER_GAME_PREFERENCE (
  user_id     INTEGER NOT NULL,
  game_id     INTEGER NOT NULL,
  preference  TEXT NOT NULL CHECK (preference IN ('Like', 'Dislike')),
  added_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, game_id),
  FOREIGN KEY (user_id) REFERENCES USER (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (game_id) REFERENCES GAME (game_id) ON DELETE CASCADE ON UPDATE CASCADE
);

-- Answers to the "Your games" questions: at most one favorite game and one
-- game the user is playing now. Recommendations count these like a Like.
CREATE TABLE IF NOT EXISTS USER_GAME_STATUS (
  user_id  INTEGER NOT NULL,
  status   TEXT NOT NULL CHECK (status IN ('Favorite', 'Playing')),
  game_id  INTEGER NOT NULL,
  set_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, status),
  FOREIGN KEY (user_id) REFERENCES USER (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (game_id) REFERENCES GAME (game_id) ON DELETE CASCADE ON UPDATE CASCADE
);

-- Games suggested to a user, with a match score.
CREATE TABLE IF NOT EXISTS RECOMMENDATION (
  user_id       INTEGER NOT NULL,
  game_id       INTEGER NOT NULL,
  match_score   REAL NOT NULL CHECK (match_score >= 0 AND match_score <= 100),
  generated_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, game_id),
  FOREIGN KEY (user_id) REFERENCES USER (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (game_id) REFERENCES GAME (game_id) ON DELETE CASCADE ON UPDATE CASCADE
);
