"""Run in PyCharm: right-click test_db.py, Run 'Python tests in test_db'.
Uses a throwaway in-memory database, so it never touches game.db."""
import unittest
import db


class DbTests(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:")
        db.init_db(self.c)
        self.gamer = db.add_gamer_account(self.c, "alice", "hash", "Alice")
        self.dev = db.add_developer_account(self.c, "bob", "hash", "Bob", "Bob Games")
        self.g1 = db.add_game(self.c, self.dev, "Space Raiders", "Shooter", "2023-05-01",
                              None, None, "Action, Shooter")
        self.g2 = db.add_game(self.c, None, "Space Farm", None, None, None, None, "Action, Simulation")
        self.g3 = db.add_game(self.c, None, "Cozy Farm", None, None, None, None, "Simulation, Casual")

    def test_username_unique_ignoring_case(self):
        with self.assertRaisesRegex(db.DbError, "already taken"):
            db.add_gamer_account(self.c, "ALICE", "hash", "Other")

    def test_upgrade_and_lookup(self):
        db.upgrade_to_developer(self.c, self.gamer, "Alice Studio")
        user = db.get_user_by_username(self.c, "alice")
        self.assertEqual((user["account_type"], user["studio_name"]), ("Developer", "Alice Studio"))
        with self.assertRaisesRegex(db.DbError, "already a developer"):
            db.upgrade_to_developer(self.c, self.gamer, "Again")

    def test_ownership_rule(self):
        with self.assertRaisesRegex(db.DbError, "your own games"):
            db.update_game(self.c, self.g1, self.gamer, title="Hacked")
        db.update_game(self.c, self.g1, self.dev, title="Space Raiders 2", genre_names=["Action"])
        game = db.get_game(self.c, self.g1)
        self.assertEqual((game["title"], game["genres"], game["developer_name"]),
                         ("Space Raiders 2", ["Action"], "Bob Games"))

    def test_like_dislike_flip_keeps_one_row(self):
        db.like_game(self.c, self.gamer, self.g1)
        db.dislike_game(self.c, self.gamer, self.g1)
        prefs = db.get_user_preferences(self.c, self.gamer)
        self.assertEqual([(p["game_id"], p["preference"]) for p in prefs], [(self.g1, "Dislike")])
        db.remove_game_preference(self.c, self.gamer, self.g1)
        with self.assertRaises(db.DbError):
            db.remove_game_preference(self.c, self.gamer, self.g1)

    def test_recommendations(self):
        # Cold start: everything unrated, most popular first
        self.assertEqual(db.generate_recommendations(self.c, self.gamer, 10), 3)
        # Liking an Action game should surface the other Action game, not the farm-only one
        db.like_game(self.c, self.gamer, self.g1)
        db.generate_recommendations(self.c, self.gamer, 10)
        recs = db.get_recommendations(self.c, self.gamer)
        self.assertEqual([r["game_id"] for r in recs], [self.g2])
        self.assertEqual(recs[0]["match_score"], 50.0)   # 1 of 2 genres matches

    def test_favorite_and_playing_answers(self):
        db.set_game_status(self.c, self.gamer, "Favorite", self.g1)
        db.set_game_status(self.c, self.gamer, "Favorite", self.g3)      # changing the answer replaces it
        db.set_game_status(self.c, self.gamer, "Playing", self.g2)
        answers = db.get_game_statuses(self.c, self.gamer)
        self.assertEqual((answers["Favorite"]["title"], answers["Playing"]["title"]), ("Cozy Farm", "Space Farm"))
        db.set_game_status(self.c, self.gamer, "Playing", None)          # None clears it
        self.assertIsNone(db.get_game_statuses(self.c, self.gamer)["Playing"])
        with self.assertRaisesRegex(db.DbError, "Game not found"):
            db.set_game_status(self.c, self.gamer, "Playing", 999)
        with self.assertRaisesRegex(db.DbError, "Status must be"):
            db.set_game_status(self.c, self.gamer, "Wishlist", self.g1)

    def test_favorite_counts_like_a_like(self):
        # No likes, but a favorite Action game: Space Farm (Action) is suggested, the favorite itself is not
        db.set_game_status(self.c, self.gamer, "Favorite", self.g1)
        self.assertTrue(db.has_taste_data(self.c, self.gamer))
        db.generate_recommendations(self.c, self.gamer, 10)
        recs = db.get_recommendations(self.c, self.gamer)
        self.assertEqual([(r["game_id"], r["match_score"]) for r in recs], [(self.g2, 50.0)])

    def test_popularity_and_search(self):
        db.like_game(self.c, self.gamer, self.g2)
        db.recalculate_popularity(self.c)
        results = db.search_games(self.c, title="space")
        self.assertEqual(results[0]["title"], "Space Farm")   # popular one first

    def test_removing_developer_keeps_games(self):
        self.assertEqual(db.remove_user_account(self.c, self.dev), 1)
        self.assertIsNone(db.get_game(self.c, self.g1)["developer_id"])


if __name__ == "__main__":
    unittest.main()
