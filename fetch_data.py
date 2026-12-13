from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import os
from pathlib import Path
import tempfile
from typing import Any

import requests

DEFAULT_ENDPOINTS: dict[str, str] = {
    "community": "https://vrc-ta-hub.com/api/v1/community/?format=json",
    "event": "https://vrc-ta-hub.com/api/v1/event/?format=json",
    "lt": "https://vrc-ta-hub.com/api/v1/event_detail/?format=json",
}
DEFAULT_OUTPUT_DIR: Path = Path(__file__).resolve().parent / "docs"
DEFAULT_TIMEOUT: float = 30


def _write_json_atomic(target_path: Path, data: Any) -> None:
    output_dir = target_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_dir,
            prefix=f".{target_path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            json.dump(data, tmp_file, ensure_ascii=False, indent=4)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except FileNotFoundError:
                pass


def fetch_all(
    endpoints: Mapping[str, str] = DEFAULT_ENDPOINTS,
    output_dir: str | os.PathLike[str] = DEFAULT_OUTPUT_DIR,
    http_get: Callable[..., Any] = requests.get,
    timeout: float | tuple[float, float] = DEFAULT_TIMEOUT,
) -> list[Path]:
    out_dir = Path(output_dir)
    written: list[Path] = []

    for name, url in endpoints.items():
        response = http_get(url, timeout=timeout)
        response.raise_for_status()
        data = response.json()

        target_path = out_dir / f"{name}.json"
        _write_json_atomic(target_path, data)
        print(f"JSONデータを{name}.jsonに保存しました。")
        written.append(target_path)

    return written


if __name__ == "__main__":
    fetch_all()
