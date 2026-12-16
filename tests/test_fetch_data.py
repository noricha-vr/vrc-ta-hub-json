from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import fetch_data


class FakeResponse:
    def __init__(
        self,
        payload: object = None,
        *,
        status_error: Exception | None = None,
        json_error: Exception | None = None,
    ) -> None:
        self._payload = payload
        self._status_error = status_error
        self._json_error = json_error

    def raise_for_status(self) -> None:
        if self._status_error is not None:
            raise self._status_error

    def json(self) -> object:
        if self._json_error is not None:
            raise self._json_error
        return self._payload


class TestFetchData(unittest.TestCase):
    def test_defaults_are_cwd_independent(self) -> None:
        self.assertEqual(fetch_data.DEFAULT_OUTPUT_DIR, REPO_ROOT / "docs")
        self.assertEqual(
            set(fetch_data.DEFAULT_ENDPOINTS.keys()),
            {"community", "event", "lt"},
        )
        self.assertEqual(fetch_data.DEFAULT_TIMEOUT, 30)

    def test_fetch_all_writes_formatted_json_with_0644_and_message(self) -> None:
        endpoints = {
            "community": "https://example.invalid/api/community/",
            "event": "https://example.invalid/api/event/",
        }
        payloads = {
            endpoints["community"]: [{"id": 1, "name": "技術集会"}],
            endpoints["event"]: [{"id": 2, "title": "ライトニングトーク"}],
        }
        calls: list[tuple[str, float]] = []

        def fake_get(url: str, *, timeout: float) -> FakeResponse:
            calls.append((url, timeout))
            return FakeResponse(payloads[url])

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir) / "docs"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                written = fetch_data.fetch_all(
                    endpoints=endpoints,
                    output_dir=out_dir,
                    http_get=fake_get,
                    timeout=15,
                )

            self.assertEqual(
                calls,
                [
                    (endpoints["community"], 15),
                    (endpoints["event"], 15),
                ],
            )
            self.assertEqual(
                written,
                [out_dir / "community.json", out_dir / "event.json"],
            )

            for name, url in endpoints.items():
                path = out_dir / f"{name}.json"
                raw_text = path.read_text(encoding="utf-8")
                expected_text = json.dumps(
                    payloads[url], ensure_ascii=False, indent=4
                )
                self.assertEqual(raw_text, expected_text)
                self.assertNotIn("\\u", raw_text)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)

            leftover_tmps = list(out_dir.glob("*.tmp"))
            self.assertEqual(leftover_tmps, [])
            self.assertEqual(
                stdout.getvalue().splitlines(),
                [
                    "JSONデータをcommunity.jsonに保存しました。",
                    "JSONデータをevent.jsonに保存しました。",
                ],
            )

    def test_timeout_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            target = out_dir / "community.json"
            original = '{"existing": true}'
            target.write_text(original, encoding="utf-8")

            def fake_get(url: str, *, timeout: float) -> FakeResponse:
                raise requests.Timeout(f"timed out after {timeout}s: {url}")

            with self.assertRaises(requests.Timeout):
                fetch_data.fetch_all(
                    endpoints={"community": "https://example.invalid/community"},
                    output_dir=out_dir,
                    http_get=fake_get,
                )

            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_http_error_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            target = out_dir / "event.json"
            original = '{"existing": "event"}'
            target.write_text(original, encoding="utf-8")

            def fake_get(url: str, *, timeout: float) -> FakeResponse:
                return FakeResponse(status_error=requests.HTTPError("500 Server Error"))

            with self.assertRaises(requests.HTTPError):
                fetch_data.fetch_all(
                    endpoints={"event": "https://example.invalid/event"},
                    output_dir=out_dir,
                    http_get=fake_get,
                )

            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_json_decode_error_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            target = out_dir / "lt.json"
            original = '{"existing": "lt"}'
            target.write_text(original, encoding="utf-8")

            def fake_get(url: str, *, timeout: float) -> FakeResponse:
                return FakeResponse(json_error=ValueError("invalid json"))

            with self.assertRaises(ValueError):
                fetch_data.fetch_all(
                    endpoints={"lt": "https://example.invalid/lt"},
                    output_dir=out_dir,
                    http_get=fake_get,
                )

            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_serialization_failure_cleans_tmp_and_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            target = out_dir / "community.json"
            original = '{"existing": "keep"}'
            target.write_text(original, encoding="utf-8")

            def fake_get(url: str, *, timeout: float) -> FakeResponse:
                return FakeResponse({"unserializable": object()})

            with self.assertRaises(TypeError):
                fetch_data.fetch_all(
                    endpoints={"community": "https://example.invalid/community"},
                    output_dir=out_dir,
                    http_get=fake_get,
                )

            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(list(out_dir.glob(".*")), [])
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_atomic_replace_failure_cleans_tmp_and_preserves_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            target = out_dir / "community.json"
            original = '{"existing": "keep"}'
            target.write_text(original, encoding="utf-8")

            def fake_get(url: str, *, timeout: float) -> FakeResponse:
                return FakeResponse([{"id": 1}])

            with mock.patch("fetch_data.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaises(OSError):
                    fetch_data.fetch_all(
                        endpoints={"community": "https://example.invalid/community"},
                        output_dir=out_dir,
                        http_get=fake_get,
                    )

            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(list(out_dir.glob(".*")), [])
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_fetch_all_accepts_tuple_timeout(self) -> None:
        recorded: list[tuple[str, object]] = []

        def fake_get(url: str, *, timeout: float | tuple[float, float]) -> FakeResponse:
            recorded.append((url, timeout))
            return FakeResponse([{"ok": True}])

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            with contextlib.redirect_stdout(io.StringIO()):
                written = fetch_data.fetch_all(
                    endpoints={"community": "https://example.invalid/community"},
                    output_dir=out_dir,
                    http_get=fake_get,
                    timeout=(5.0, 15.0),
                )

            self.assertEqual(written, [out_dir / "community.json"])
            self.assertEqual(recorded, [("https://example.invalid/community", (5.0, 15.0))])


class TestUpdateScript(unittest.TestCase):
    def test_update_sh_posix_syntax(self) -> None:
        script = REPO_ROOT / "update.sh"
        result = subprocess.run(
            ["sh", "-n", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_update_sh_resolves_script_dir_from_other_cwd(self) -> None:
        script = REPO_ROOT / "update.sh"
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            stub_python = tmp_path / "fake-python.sh"
            stub_python.write_text("#!/bin/sh\nprintf '%s\\n' \"$1\"\n", encoding="utf-8")
            stub_python.chmod(0o755)

            env = os.environ.copy()
            env["PYTHON"] = str(stub_python)
            result = subprocess.run(
                ["sh", str(script)],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertEqual(
                Path(result.stdout.strip()).resolve(),
                (REPO_ROOT / "fetch_data.py").resolve(),
            )


if __name__ == "__main__":
    unittest.main()
