"""
Automated Test Suite — Uzhavan AI Field Evidence Trust Engine
==============================================================
Covers GPS validation, challenge lifecycle & replay protection, image security
& hashing (SHA-256 + dHash), EXIF forensics, risk/trust scoring, review workflow,
and authorization enforcement.
"""

import io
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

# Configure isolated temp DB and private storage before importing app
_TMP_DIR = Path(tempfile.mkdtemp(prefix="uzhavan_trust_test_"))
os.environ["TRUST_DB_PATH"] = str(_TMP_DIR / "test_trust.db")
os.environ["TRUST_PRIVATE_STORAGE_DIR"] = str(_TMP_DIR / "private_storage")

import dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False

# Allow running API route tests in environments without optional langgraph/boto3 runtime deps
import sys
import types
if "langgraph" not in sys.modules:
    class _DummyGraph:
        def __init__(self, *args, **kwargs): pass
        def add_node(self, *args, **kwargs): pass
        def add_edge(self, *args, **kwargs): pass
        def add_conditional_edges(self, *args, **kwargs): pass
        def compile(self, *args, **kwargs): return self
    lg = types.ModuleType("langgraph")
    lg_graph = types.ModuleType("langgraph.graph")
    lg_graph.StateGraph = _DummyGraph
    lg_graph.START = "START"
    lg_graph.END = "END"
    sys.modules["langgraph"] = lg
    sys.modules["langgraph.graph"] = lg_graph

from app.db.trust_db import db_session, reset_db_cache_for_tests
from app.services.field_evidence_trust_service import (
    apply_reviewer_action,
    check_geofence,
    compute_dhash,
    create_capture_session,
    get_evidence_anomaly_signals,
    get_evidence_detail,
    get_private_evidence_file_path,
    get_trust_dashboard_metrics,
    get_trust_map_markers,
    hamming_distance_64,
    haversine_meters,
    issue_capture_challenge,
    list_evidence_records,
    submit_and_evaluate_evidence,
    validate_coordinates,
)
from app.services.trust_policy import POLICY, classify_gps_accuracy

try:
    from fastapi.testclient import TestClient
    from app.main import app as _fastapi_app
    _HAS_TESTCLIENT = True
except Exception:
    _fastapi_app = None
    _HAS_TESTCLIENT = False


def _make_test_jpeg(color=(34, 139, 34), size=(200, 200)) -> bytes:
    """Create a synthetic RGB gradient JPEG for testing image pipeline."""
    img = Image.new("RGB", size, color=color)
    # Add diagonal pattern so dHash has meaningful structure
    px = img.load()
    for y in range(size[1]):
        for x in range(size[0]):
            px[x, y] = ((x * 3 + color[0]) % 255, (y * 2 + color[1]) % 255, ((x + y) + color[2]) % 255)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


class TestFieldEvidenceTrustEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reset_db_cache_for_tests()
        cls.client = TestClient(_fastapi_app) if _HAS_TESTCLIENT else None

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(_TMP_DIR, ignore_errors=True)

    # ── 1. GPS & Geofence Tests ──────────────────────────────────────────────

    def test_coordinate_validation(self):
        ok, lat, lng, err = validate_coordinates(8.7642, 78.1348)
        self.assertTrue(ok)
        self.assertAlmostEqual(lat, 8.7642)
        self.assertIsNone(err)

        ok, _, _, err = validate_coordinates(95.0, 78.0)
        self.assertFalse(ok)
        self.assertEqual(err, "COORDINATES_OUT_OF_RANGE")

        ok, _, _, err = validate_coordinates(8.7, 185.0)
        self.assertFalse(ok)
        self.assertEqual(err, "COORDINATES_OUT_OF_RANGE")

        ok, _, _, err = validate_coordinates("not-a-num", 78.0)
        self.assertFalse(ok)
        self.assertEqual(err, "COORDINATES_NON_NUMERIC")

        ok, _, _, err = validate_coordinates(None, None)
        self.assertFalse(ok)
        self.assertEqual(err, "COORDINATES_MISSING")

    def test_haversine_and_accuracy_tiers(self):
        d = haversine_meters(8.7642, 78.1348, 8.7642, 78.1348)
        self.assertEqual(d, 0.0)
        d2 = haversine_meters(8.7642, 78.1348, 8.7652, 78.1348)
        self.assertGreater(d2, 100.0)
        self.assertLess(d2, 120.0)

        self.assertEqual(classify_gps_accuracy(5.0), "EXCELLENT")
        self.assertEqual(classify_gps_accuracy(25.0), "GOOD")
        self.assertEqual(classify_gps_accuracy(60.0), "LOW_CONFIDENCE")
        self.assertEqual(classify_gps_accuracy(150.0), "POOR")
        self.assertEqual(classify_gps_accuracy(None), "UNKNOWN")

    def test_geofence_missing_boundary(self):
        res = check_geofence(8.7642, 78.1348, "NONEXISTENT_SURVEY_99999", 10.0)
        self.assertEqual(res["status"], "BOUNDARY_VALIDATION_UNAVAILABLE")

    # ── 2. Challenge Lifecycle & Replay Protection ───────────────────────────

    def test_challenge_valid_and_replay_blocked(self):
        sess = create_capture_session(user_id="officer_1", capture_mode="LIVE_VERIFIED_CAPTURE", district="Thoothukudi")
        ch = issue_capture_challenge(sess["session_id"], "officer_1")
        img_bytes = _make_test_jpeg()

        res1 = submit_and_evaluate_evidence(
            raw_image_bytes=img_bytes,
            user_id="officer_1",
            capture_mode="LIVE_VERIFIED_CAPTURE",
            session_id=sess["session_id"],
            challenge_id=ch["challenge_id"],
            nonce=ch["nonce"],
            capture_lat=8.7642,
            capture_lng=78.1348,
            capture_accuracy_m=8.0,
        )
        self.assertIn(res1["verification_outcome"], ("VERIFIED", "UNVERIFIED", "NEEDS_REVIEW"))
        self.assertEqual(res1["device_integrity_status"], "NOT_AVAILABLE")

        # Replay same challenge -> hard failure -> REJECTED
        res2 = submit_and_evaluate_evidence(
            raw_image_bytes=_make_test_jpeg(color=(100, 120, 80)),
            user_id="officer_1",
            capture_mode="LIVE_VERIFIED_CAPTURE",
            session_id=sess["session_id"],
            challenge_id=ch["challenge_id"],
            nonce=ch["nonce"],
            capture_lat=8.7642,
            capture_lng=78.1348,
            capture_accuracy_m=8.0,
        )
        self.assertEqual(res2["verification_outcome"], "REJECTED")
        self.assertIn("CHALLENGE_REPLAY", res2["hard_failures"])

    def test_challenge_wrong_user_and_expired(self):
        sess = create_capture_session(user_id="officer_a", capture_mode="LIVE_VERIFIED_CAPTURE")
        ch = issue_capture_challenge(sess["session_id"], "officer_a")

        # Wrong user tries to use officer_a's challenge
        res_wrong = submit_and_evaluate_evidence(
            raw_image_bytes=_make_test_jpeg(color=(10, 50, 90)),
            user_id="officer_b",
            capture_mode="LIVE_VERIFIED_CAPTURE",
            session_id=sess["session_id"],
            challenge_id=ch["challenge_id"],
            nonce=ch["nonce"],
            capture_lat=8.7642,
            capture_lng=78.1348,
        )
        self.assertEqual(res_wrong["verification_outcome"], "REJECTED")
        self.assertIn("CHALLENGE_USER_MISMATCH", res_wrong["hard_failures"])

        # Expired challenge
        ch2 = issue_capture_challenge(sess["session_id"], "officer_a")
        past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with db_session() as conn:
            conn.execute("UPDATE capture_challenges SET expires_at = ? WHERE challenge_id = ?", (past, ch2["challenge_id"]))

        res_exp = submit_and_evaluate_evidence(
            raw_image_bytes=_make_test_jpeg(color=(70, 20, 40)),
            user_id="officer_a",
            capture_mode="LIVE_VERIFIED_CAPTURE",
            session_id=sess["session_id"],
            challenge_id=ch2["challenge_id"],
            nonce=ch2["nonce"],
            capture_lat=8.7642,
            capture_lng=78.1348,
        )
        self.assertIn(res_exp["verification_outcome"], ("NEEDS_REVIEW", "UNVERIFIED"))

    # ── 3. Image Validation & Duplicate Detection ────────────────────────────

    def test_invalid_and_oversized_images(self):
        with self.assertRaises(ValueError):
            submit_and_evaluate_evidence(b"not an image", user_id="u1", capture_mode="GALLERY_UPLOAD")

        with self.assertRaises(ValueError):
            submit_and_evaluate_evidence(b"\xff\xd8\xff" + b"0" * 50, user_id="u1", capture_mode="GALLERY_UPLOAD")

        with self.assertRaises(ValueError):
            submit_and_evaluate_evidence(b"\xff\xd8\xff" + b"0" * (POLICY.MAX_UPLOAD_BYTES + 10), user_id="u1")

    def test_exact_duplicate_and_perceptual_similarity(self):
        orig_bytes = _make_test_jpeg(color=(55, 111, 222), size=(300, 300))
        res1 = submit_and_evaluate_evidence(
            raw_image_bytes=orig_bytes,
            user_id="u_dup_1",
            capture_mode="GALLERY_UPLOAD",
            capture_lat=8.80,
            capture_lng=78.10,
        )
        # Same exact bytes -> SHA-256 duplicate
        res2 = submit_and_evaluate_evidence(
            raw_image_bytes=orig_bytes,
            user_id="u_dup_2",
            capture_mode="GALLERY_UPLOAD",
            capture_lat=8.85,
            capture_lng=78.15,
        )
        self.assertTrue(any(m["match_type"] == "EXACT_SHA256" for m in res2["duplicate_matches"]))
        self.assertEqual(res2["verification_outcome"], "NEEDS_REVIEW")

        # Resized version -> Perceptual dHash match
        img = Image.open(io.BytesIO(orig_bytes)).resize((150, 150))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75)
        res3 = submit_and_evaluate_evidence(
            raw_image_bytes=buf.getvalue(),
            user_id="u_dup_3",
            capture_mode="GALLERY_UPLOAD",
            capture_lat=8.86,
            capture_lng=78.16,
        )
        self.assertTrue(len(res3["duplicate_matches"]) >= 1)

    # ── 4. Dashboard, Map, Review Workflow & Audit Trail ─────────────────────

    def test_dashboard_map_review_and_anomaly_integration(self):
        sess = create_capture_session(user_id="officer_rev", capture_mode="LIVE_VERIFIED_CAPTURE", district="Tenkasi")
        ch = issue_capture_challenge(sess["session_id"], "officer_rev")
        ev = submit_and_evaluate_evidence(
            raw_image_bytes=_make_test_jpeg(color=(88, 177, 66)),
            user_id="officer_rev",
            capture_mode="LIVE_VERIFIED_CAPTURE",
            session_id=sess["session_id"],
            challenge_id=ch["challenge_id"],
            nonce=ch["nonce"],
            capture_lat=9.12,
            capture_lng=77.45,
            capture_accuracy_m=7.5,
            district="Tenkasi",
            village="Sivagiri",
            crop_name="Rice (Paddy)",
        )
        ev_id = ev["evidence_id"]

        # Private image path exists for preview & original
        self.assertIsNotNone(get_private_evidence_file_path(ev_id, "preview"))
        self.assertIsNotNone(get_private_evidence_file_path(ev_id, "original"))

        # Dashboard & Map & List
        dash = get_trust_dashboard_metrics()
        self.assertGreaterEqual(dash["kpis"]["total_submissions"], 1)
        listed = list_evidence_records(district="Tenkasi")
        self.assertGreaterEqual(listed["total"], 1)
        mapped = get_trust_map_markers(district="Tenkasi")
        self.assertGreaterEqual(mapped["total"], 1)

        # Reject without reason must raise ValueError
        with self.assertRaises(ValueError):
            apply_reviewer_action(ev_id, "admin_1", "REJECT", "")

        # Verify with note updates status & writes audit trail
        updated = apply_reviewer_action(ev_id, "admin_1", "VERIFY", "Parcel verified against field notes")
        self.assertEqual(updated["verification_outcome"], "VERIFIED")
        self.assertTrue(any(a["event_type"] == "REVIEWER_VERIFY" for a in updated["audit_trail"]))

        # Anomaly signals exported cleanly
        signals = get_evidence_anomaly_signals()
        self.assertIsInstance(signals, list)

    def test_api_auth_and_endpoints_if_available(self):
        if not self.client:
            self.skipTest("FastAPI/Starlette version mismatch in local host environment")
        r_unauth = self.client.get("/api/admin/evidence-trust/dashboard")
        self.assertEqual(r_unauth.status_code, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
