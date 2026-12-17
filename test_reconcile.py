"""Offline tests with simulated API and model responses. Run: python3 -m unittest"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import reconcile as app

CATALOG = app.load_catalog(Path(__file__).with_name("catalog.csv"))
SAMPLE = {
    "Tokyo (Acoustic)": [("CAT-002", "High")],
    "Velocity (Extended Jam)": [("CAT-007", "High")],
}


def tour(*setlists):
    shows = [{"date": "2024-11-15", "venue": "Venue", "setlist": list(s)} for s in setlists]
    return {"status": "success", "data": {"shows": shows}}


def completion(content, reason="stop"):
    return {"choices": [{"finish_reason": reason, "message": {"content": content}}]}


def model(answers):
    """Simulate OpenAI, so validation of the raw response is tested too."""
    def respond(url, *, payload, **_):
        tracks = json.loads(payload["messages"][1]["content"])["tracks"]
        return completion(json.dumps({
            key: [{"id": i, "confidence": c} for i, c in answers.get(title, [])]
            for key, title in tracks.items()}))
    return respond


class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.stderr = io.StringIO()
        for context in (patch.dict(os.environ, OPENAI_API_KEY="test"),
                        patch("time.sleep"),
                        contextlib.redirect_stdout(io.StringIO()),
                        contextlib.redirect_stderr(self.stderr)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)

    def match(self, title, answer=(), catalog=CATALOG):
        with patch.object(app, "request_json", side_effect=model({title: answer})):
            rows = app.reconcile([("2024-11-15", "Venue", title)], catalog, "test")
        return [row[3:] for row in rows]

    def test_empty_reply_for_short_title_with_tour_evidence(self):
        tracks = app.flatten_tour(tour(["Tokyo (Acoustic)", "Wonderwall"], ["Midnight In Tokyo"]))
        with patch.object(app, "request_json", side_effect=model({})):
            rows = app.reconcile(tracks, CATALOG, "test")
        self.assertEqual(rows[0][3:], ("CAT-002", "Review"))
        self.assertEqual(rows[1][3:], ("None", "None"))

    def test_short_title_needs_unique_tour_evidence(self):
        self.assertEqual(self.match("Tokyo (Acoustic)"), [("None", "None")])
        titles = {"midnight in tokyo": ["A"], "tokyo lights": ["B"]}
        self.assertIsNone(app.tour_candidate("Tokyo", titles, {"A"}))

    def test_sample_tour(self):
        payload = tour(
            ["Neon Dreams", "Tokyo (Acoustic)", "Desert Rain / Ocean Avenue",
             "Wonderwall", "Shattered Glass"],
            ["Neon Dreams", "Velocity (Extended Jam)", "Golden Gate",
             "Midnight In Tokyo", "Smsls Lk Tn Sprt"])
        with patch.object(app, "request_json", side_effect=model(SAMPLE)) as request:
            rows = app.reconcile(app.flatten_tour(payload), CATALOG, "test")
        self.assertEqual([row[3:] for row in rows], [
            ("CAT-001", "Exact"), ("CAT-002", "High"), ("CAT-004", "Exact"),
            ("CAT-005", "Exact"), ("None", "None"), ("CAT-003", "Exact"),
            ("CAT-001", "Exact"), ("CAT-007", "High"), ("CAT-006", "Exact"),
            ("CAT-002", "Exact"), ("None", "None")])
        self.assertEqual(request.call_count, 1)

    def test_false_positive_is_downgraded(self):
        self.assertEqual(self.match("Wonderwall", [("CAT-009", "High")]),
                         [("CAT-009", "Review")])

    def test_misspelling_stays_high(self):
        self.assertEqual(self.match("Shttrd Glss", [("CAT-003", "High")]),
                         [("CAT-003", "High")])

    def test_medley_separators(self):
        for separator in (" / ", "/", " > ", " & ", ", "):
            with self.subTest(separator):
                self.assertEqual(self.match(f"Desert Rain{separator}Ocean Avenue"),
                                 [("CAT-004", "Exact"), ("CAT-005", "Exact")])

    def test_medley_reprise_is_one_work(self):
        self.assertEqual(self.match("Desert Rain / Ocean Avenue / Desert Rain"),
                         [("CAT-004", "Exact"), ("CAT-005", "Exact")])

    def test_fuzzy_medley(self):
        answer = [("CAT-004", "High"), ("CAT-002", "High"), ("CAT-004", "High")]
        self.assertEqual(self.match("Dsrt Rain / Tokyo", answer),
                         [("CAT-004", "High"), ("CAT-002", "High")])

    def test_medley_with_cover(self):
        self.assertEqual(self.match("Desert Rain / Wonderwall", [("CAT-004", "High")]),
                         [("CAT-004", "High")])

    def test_song_omitted_by_ai_needs_review(self):
        self.assertEqual(self.match("Desert Rain / Wonderwall"), [("CAT-004", "Review")])

    def test_medley_song_is_not_evidence_for_another_title(self):
        self.assertEqual(self.match("Neon Dreams / Wonderwall", [("CAT-012", "High")]),
                         [("CAT-012", "Review"), ("CAT-001", "Review")])

    def test_omitted_song_with_performance_note_needs_review(self):
        self.assertEqual(self.match("Desert Rain (Reprise) / Wonderwall"), [("CAT-004", "Review")])

    def test_more_matches_than_songs_needs_review(self):
        answer = [("CAT-004", "High"), ("CAT-005", "High")]
        self.assertEqual(self.match("Desert Rain into Ocean Avenue", answer),
                         [("CAT-004", "Review"), ("CAT-005", "Review")])

    def test_duplicate_catalog_title_needs_review(self):
        catalog = {**CATALOG, "CAT-999": "Neon Dreams"}
        self.assertEqual(self.match("Neon Dreams", catalog=catalog), [("None", "Review")])

    def test_invalid_catalogs_stop_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "catalog.csv")
            for text, message in (("id,name\n1,Song\n", "must have catalog_id"),
                                  ("catalog_id,title\n1,A\n1,B\n", "duplicate ID")):
                with self.subTest(message):
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        app.load_catalog(path)

    def test_missing_api_key_stops_the_run(self):
        with patch.dict(os.environ, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                self.match("Wonderwall")

    def test_interrupted_write_keeps_previous_report(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "report.csv")
            path.write_text("previous", encoding="utf-8")

            def interrupted():
                yield ("2024-11-15", "Venue", "Song", "None", "None")
                raise OSError("disk full")

            with self.assertRaises(OSError):
                app.write_report(path, interrupted())
            self.assertEqual(path.read_text(encoding="utf-8"), "previous")
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_bad_records_are_skipped(self):
        payload = tour(["Neon Dreams", "", None])
        payload["data"]["shows"] += [{"date": "bad"}, None]
        self.assertEqual(len(app.flatten_tour(payload)), 1)
        self.assertEqual(self.stderr.getvalue().count("Skipped"), 4)
        with self.assertRaises(ValueError):
            app.flatten_tour(tour([""]))

    def test_failed_batch_keeps_other_results(self):
        tracks = [("2024-11-15", "Venue", f"Song {n}") for n in range(30)]
        good = model({})

        def second_fails(url, **kwargs):
            if request.call_count == 2:
                raise ValueError("HTTP 500")
            return good(url, **kwargs)

        with patch.object(app, "request_json", side_effect=second_fails) as request:
            rows = app.reconcile(tracks, CATALOG, "test")
        self.assertEqual([row[4] for row in rows], ["None"] * 25 + ["Review"] * 5)

    def test_unusable_model_responses_stop_the_run(self):
        bad_id = json.dumps({"track_1": [{"id": "CAT-XXX", "confidence": "High"}]})
        for response in ({}, completion("{"), completion("{}"), completion(bad_id),
                         completion("{}", reason="length")):
            with self.subTest(response), patch.object(app, "request_json", return_value=response):
                with self.assertRaises(ValueError):
                    app.reconcile([("2024-11-15", "Venue", "Song")], CATALOG, "test")

    def test_http_retries(self):
        def failure(code):
            return HTTPError("http://x", code, "error", {}, None)

        with patch.object(app, "urlopen", side_effect=[failure(500), io.BytesIO(b"{}")]):
            self.assertEqual(app.request_json("http://x"), {})
        for code, attempts in ((503, 3), (404, 1)):
            with patch.object(app, "urlopen", side_effect=failure(code)) as request:
                with self.assertRaises(ValueError):
                    app.request_json("http://x")
                self.assertEqual(request.call_count, attempts)


if __name__ == "__main__":
    unittest.main()
