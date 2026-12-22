"""파일을 통째로 바꿔 쓰기. 도중에 실패하면 원래 파일이 그대로 남는다."""

from __future__ import annotations

import itertools
import os
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


def _in_use(path: Path, error: PermissionError) -> PermissionError:
    return PermissionError(error.errno, "읽기 전용이거나 다른 프로그램이 열고 있는 파일입니다", str(path))


def write_file(path: Path, data: bytes) -> None:
    """같은 폴더의 임시 파일에 다 쓴 뒤 path와 바꾼다. 실패하면 OSError를 내고 path는 건드리지 않는다."""
    # 심볼릭 링크면 링크가 아니라 링크가 가리키는 파일을 바꾼다.
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    exists = target.exists()
    if exists:
        # POSIX의 replace는 읽기 전용 파일도 바꾸므로, 쓸 수 있는 파일인지 먼저 확인한다.
        try:
            target.open("r+b").close()
        except PermissionError as e:
            raise _in_use(path, e) from e

    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if exists:
            shutil.copymode(target, tmp_name)
        try:
            os.replace(tmp_name, target)
        except PermissionError as e:  # Windows에서는 다른 프로그램이 열어 둔 파일을 바꿀 수 없다
            raise _in_use(path, e) from e
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_backup(path: Path, data: bytes) -> Path:
    """path 옆에 백업을 만들고 그 경로를 돌려준다. 이미 있거나 동시에 만드는 백업은 덮어쓰지 않는다."""
    stamp = f".bak.{datetime.now():%Y%m%d-%H%M%S}"
    for suffix in itertools.chain((".bak", stamp), (f"{stamp}-{n}" for n in itertools.count(2))):
        backup = path.with_name(path.name + suffix)
        try:
            backup.open("xb").close()  # 이름부터 차지한다
        except FileExistsError:
            continue
        break
    try:
        write_file(backup, data)
    except BaseException:
        try:
            backup.unlink()  # 방금 만든 빈 파일이다
        except OSError:
            pass
        raise
    return backup


@dataclass(frozen=True)
class WrittenFile:
    """적용하면서 바꾼 파일. 되돌릴 때 쓴다."""

    path: Path
    before: bytes
    after: bytes

    def changed_since(self) -> bool:
        """적용한 뒤에 다른 프로그램이 바꾸거나 지웠는지."""
        try:
            return self.path.read_bytes() != self.after
        except OSError:
            return True


def undo(files: Iterable[WrittenFile]) -> None:
    """모두 적용하기 전 내용으로 되돌린다. 적용한 뒤에 바뀐 파일은 지금 내용을 백업해 둔다.

    하나라도 쓰지 못하면 이미 되돌린 것도 원래대로 놓고 OSError를 낸다.
    """
    done: list[tuple[Path, bytes | None]] = []  # None이면 되돌리기 전에 없던 파일
    try:
        for file in files:
            current = file.path.read_bytes() if file.path.exists() else None
            if current is not None and current != file.after:
                write_backup(file.path, current)
            write_file(file.path, file.before)
            done.append((file.path, current))
    except OSError as e:
        stuck = []
        for path, data in done:
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    write_file(path, data)
            except OSError:
                stuck.append(str(path))
        if stuck:
            raise OSError(f"{e}. 일부 파일만 되돌아갔습니다: {', '.join(stuck)}") from e
        raise
