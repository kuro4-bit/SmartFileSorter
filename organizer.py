import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import time
import unicodedata
import uuid
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime
from pathlib import Path


SOURCES = ("downloads", "desktop")
INSTALLERS = {".exe", ".msi"}
IGNORED = {".crdownload", ".part", ".partial", ".download", ".tmp", ".lnk", ".url"}
KNOWN_FOLDERS = {
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
}
DATE_FIELD = re.compile(r"\{(YYYY-MM-DD|YYYY-MM|YYYY|MM|DD)\}")
MAX_ERRORS = 30


def validate_batch_id(batch):
    if type(batch) is not int or not 0 < batch < 2**63:
        raise ValueError("Đợt dọn không hợp lệ.")


def known_folder(name):
    if os.name == "nt":
        folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(
            uuid.UUID(KNOWN_FOLDERS[name]).bytes_le
        )
        result = ctypes.c_wchar_p()
        get_path = ctypes.windll.shell32.SHGetKnownFolderPath
        get_path.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        if get_path(ctypes.byref(folder_id), 0, None, ctypes.byref(result)) == 0:
            try:
                return Path(result.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(ctypes.cast(result, ctypes.c_void_p))
    display_name = "Downloads" if name == "downloads" else "Desktop"
    return Path.home() / display_name


def default_config():
    return {
        "sources": {name: str(known_folder(name)) for name in SOURCES},
        "installer_days": 7,
        "rules": [
            dict(name="Báo giá", scope="all", contains="baogia", extensions="",
                 destination="Đã phân loại/Báo giá/{YYYY-MM}"),
            dict(name="Hình ảnh", scope="all", contains="", extensions="png jpg jpeg webp gif heic bmp",
                 destination="Đã phân loại/Hình ảnh/{YYYY-MM-DD}"),
            dict(name="Tài liệu", scope="all", contains="", extensions="pdf doc docx xls xlsx ppt pptx txt csv",
                 destination="Đã phân loại/Tài liệu"),
            dict(name="Tệp nén", scope="all", contains="", extensions="zip rar 7z gz tar",
                 destination="Đã phân loại/Tệp nén"),
        ],
    }


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("Cấu hình không hợp lệ.")
    sources = config.get("sources")
    if not isinstance(sources, dict):
        raise ValueError("Cần đường dẫn Downloads và Desktop.")
    source_paths = {}
    for name in SOURCES:
        value = sources.get(name)
        if not isinstance(value, str) or not Path(value.strip()).is_absolute():
            raise ValueError("Đường dẫn Downloads và Desktop phải là đường dẫn tuyệt đối.")
        source_paths[name] = Path(value.strip()).resolve()
    if source_paths["desktop"] == source_paths["downloads"]:
        raise ValueError("Downloads và Desktop cần trỏ tới hai thư mục khác nhau.")
    days = config.get("installer_days")
    if type(days) is not int or not 1 <= days <= 3650:
        raise ValueError("Tuổi bộ cài phải là số nguyên từ 1 đến 3650 ngày.")
    rules = config.get("rules")
    if not isinstance(rules, list) or len(rules) > 50:
        raise ValueError("Bạn có thể tạo tối đa 50 luật.")
    clean_rules = []
    for index, rule in enumerate(rules, 1):
        fields = ("name", "scope", "contains", "extensions", "destination")
        if not isinstance(rule, dict) or any(not isinstance(rule.get(key), str) for key in fields):
            raise ValueError(f"Luật {index} không hợp lệ.")
        clean = {key: rule[key].strip() for key in fields}
        if not clean["name"] or clean["scope"] not in (*SOURCES, "all"):
            raise ValueError(f"Luật {index} cần tên và thư mục áp dụng.")
        if not clean["contains"] and not extension_set(clean["extensions"]):
            raise ValueError(f"Luật {index} cần từ khóa hoặc đuôi tệp.")
        if clean["contains"] and not search_text(clean["contains"]):
            raise ValueError(f"Từ khóa của luật {index} cần có chữ hoặc số.")
        if not clean["destination"]:
            raise ValueError(f"Luật {index} cần thư mục đích.")
        if any(char in DATE_FIELD.sub("", clean["destination"]) for char in "{}"):
            raise ValueError(f"Luật {index} có mẫu ngày không hợp lệ.")
        clean_rules.append(clean)
    return {"sources": {name: str(path) for name, path in source_paths.items()},
            "installer_days": days, "rules": clean_rules}


def extension_set(text):
    values = re.split(r"[\s,;]+", text.casefold())
    return {"." + value.lstrip(".") for value in values if value.strip(".")}


def search_text(text):
    normalized = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    return "".join(char for char in normalized if char.isalnum())


def destination_folder(template, source, modified):
    date = datetime.fromtimestamp(modified)
    values = {
        "YYYY": date.strftime("%Y"), "MM": date.strftime("%m"), "DD": date.strftime("%d"),
        "YYYY-MM": date.strftime("%Y-%m"), "YYYY-MM-DD": date.strftime("%Y-%m-%d"),
    }
    return (source / DATE_FIELD.sub(lambda field: values[field[1]], template)).resolve()


def stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def is_trash_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def is_trash_directory(info):
    return stat.S_ISDIR(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_DIRECTORY
    )


def trash_item_id(relative, info):
    identity = [str(relative), stamp(info), info.st_mode,
                getattr(info, "st_file_attributes", 0)]
    return hashlib.sha256(json.dumps(identity).encode("ascii")).hexdigest()


def file_stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("Đường dẫn không còn là tệp thông thường.")
    return stamp(info)


def matches(path, expected):
    try:
        return file_stamp(path) == expected
    except OSError:
        return False


def free_path(folder, filename, reserved):
    name = Path(filename)
    candidate = folder / name
    counter = 2
    while candidate in reserved or os.path.lexists(candidate):
        candidate = folder / f"{name.stem} ({counter}){name.suffix}"
        counter += 1
    reserved.add(candidate)
    return candidate


def rename_without_replace(source, target):
    if os.name == "nt":
        source.rename(target)
    else:
        os.link(source, target, follow_symlinks=False)
        try:
            source.unlink()
        except OSError:
            target.unlink()
            raise


def copy_file(source, target):
    if os.name == "nt":
        copy = ctypes.WinDLL("kernel32", use_last_error=True).CopyFileW
        copy.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.BOOL]
        if not copy(str(source), str(target), True):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        shutil.copy2(source, target)


def transfer(source, target, expected, record_target):
    if source.parent.resolve() != source.parent or target.parent.resolve() != target.parent:
        raise OSError("Đường dẫn thư mục đã thay đổi. Hãy kiểm tra lại rồi xem trước.")
    if not matches(source, expected):
        raise OSError("Tệp đã thay đổi hoặc đã được di chuyển.")
    if os.path.lexists(target):
        raise FileExistsError("Vị trí đích đã có tệp.")
    target.parent.mkdir(parents=True, exist_ok=True)
    record_target(expected)
    try:
        rename_without_replace(source, target)
        return
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
            raise

    # Publish a fully copied file before removing the original across drives.
    staging = target.parent / f".sorter-{uuid.uuid4().hex}.tmp"
    try:
        copy_file(source, staging)
        if not matches(source, expected):
            raise OSError("Tệp đã thay đổi trong khi sao chép.")
        copied = file_stamp(staging)
        record_target(copied)
        rename_without_replace(staging, target)
        try:
            source.unlink()
        except OSError:
            if matches(source, expected) and matches(target, copied):
                target.unlink()
            raise
    finally:
        staging.unlink(missing_ok=True)


@contextmanager
def state_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "session.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SystemExit("Smart File Sorter đang chạy. Hãy mở lại tab của phiên đó.") from error
        yield


class Organizer:
    def __init__(self, state, initial_config=None):
        self.state = state.resolve()
        self.trash = self.state / "trash"
        self.db = sqlite3.connect(self.state / "organizer.sqlite3", isolation_level=None,
                                  check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, config TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS batches (
                id INTEGER PRIMARY KEY, started TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS operations (
                id INTEGER PRIMARY KEY, batch INTEGER NOT NULL, source TEXT NOT NULL,
                target TEXT NOT NULL, state TEXT NOT NULL, expected TEXT NOT NULL,
                result TEXT, message TEXT
            );
        """)
        self.plan = None
        row = self.db.execute("SELECT config FROM settings WHERE id = 1").fetchone()
        self.config = json.loads(row["config"]) if row else validate_config(
            initial_config or default_config()
        )
        pending = self.db.execute(
            "SELECT * FROM operations WHERE state IN ('moving', 'undoing', 'purging')"
        ).fetchall()
        for operation in pending:
            if operation["state"] == "purging":
                self.finish_purge(operation["id"], Path(operation["target"]))
            else:
                self.reconcile(operation)

    def save(self, config):
        clean = validate_config(config)
        for source in clean["sources"].values():
            if Path(source).is_relative_to(self.state):
                raise ValueError("Thư mục nguồn phải nằm ngoài vùng dữ liệu của ứng dụng.")
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(clean),))
        self.config = clean
        self.plan = None
        return clean

    def preview(self):
        reserved = set()
        rows = []
        errors = []
        skipped = 0
        roots = {name: Path(self.config["sources"][name]).resolve() for name in SOURCES}
        cutoff = time.time() - self.config["installer_days"] * 86400
        rules = [(rule, extension_set(rule["extensions"]), search_text(rule["contains"]))
                 for rule in self.config["rules"]]
        for name, root in roots.items():
            try:
                entries = sorted(root.iterdir(), key=lambda path: path.name.casefold())
            except OSError as error:
                errors.append(f"{name.title()} · {error}")
                continue
            for source in entries:
                try:
                    info = source.lstat()
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    if (source.name.startswith((".", "~$")) or source.suffix.casefold() in IGNORED
                            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_SYSTEM):
                        skipped += 1
                        continue
                    extension = source.suffix.casefold()
                    if extension in INSTALLERS:
                        folder = self.trash / uuid.uuid4().hex
                        rule_name = "Bộ cài cũ"
                        kind = "trash"
                        if info.st_mtime > cutoff:
                            skipped += 1
                            continue
                    else:
                        kind = "move"
                        filename = search_text(source.name)
                        rule = next((rule for rule, extensions, keyword in rules
                                     if rule["scope"] in (name, "all")
                                     and (not extensions or extension in extensions)
                                     and (not rule["contains"] or (keyword and keyword in filename))), None)
                        if rule is None:
                            skipped += 1
                            continue
                        rule_name = rule["name"]
                        folder = destination_folder(rule["destination"], root, info.st_mtime)
                        if folder in roots.values() or folder.is_relative_to(self.state):
                            raise ValueError("Hãy chọn thư mục đích ngoài hai thư mục nguồn và vùng dữ liệu.")
                        if folder.exists() and not folder.is_dir():
                            raise ValueError("Đường dẫn đích đang trỏ tới một tệp.")
                    target = free_path(folder, source.name, reserved)
                    rows.append({"id": len(rows), "name": source.name, "source": str(source),
                                 "location": name, "target": str(target), "rule": rule_name,
                                 "kind": kind, "size": info.st_size, "expected": stamp(info)})
                except (OSError, ValueError, RuntimeError) as error:
                    errors.append(f"{source.name} · {error}")
        token = uuid.uuid4().hex
        self.plan = (token, rows)
        return {
            "token": token, "rows": [{key: value for key, value in row.items() if key != "expected"}
                                     for row in rows],
            "skipped": skipped, "errors": errors[:MAX_ERRORS], "error_count": len(errors),
        }

    def clean(self, token, installers):
        if self.plan is None or token != self.plan[0]:
            raise ValueError("Bản xem trước đã hết hiệu lực. Hãy quét lại hai thư mục.")
        if not isinstance(installers, list) or any(type(item) is not int for item in installers):
            raise ValueError("Danh sách bộ cài không hợp lệ.")
        choices = set(installers)
        rows = [row for row in self.plan[1] if row["kind"] == "move" or row["id"] in choices]
        if not rows:
            raise ValueError("Chưa có tệp để dọn.")
        self.plan = None
        batch = self.db.execute("INSERT INTO batches (started) VALUES (?)",
                                (datetime.now().isoformat(timespec="seconds"),)).lastrowid
        errors = []
        moved = recycled = 0
        for row in rows:
            operation = self.db.execute(
                "INSERT INTO operations (batch, source, target, state, expected) VALUES (?, ?, ?, ?, ?)",
                (batch, row["source"], row["target"], "moving", json.dumps(row["expected"])),
            ).lastrowid
            message = self.run_transfer(operation, Path(row["source"]), Path(row["target"]),
                                        row["expected"], "done")
            if message:
                errors.append(f"{row['name']} · {message}")
            elif row["kind"] == "trash":
                recycled += 1
            else:
                moved += 1
        return {"moved": moved, "recycled": recycled, "errors": errors[:MAX_ERRORS],
                "error_count": len(errors), "last": self.last_batch()}

    def trash_inventory(self):
        entries, directories, errors = {}, [], []
        try:
            root = self.trash.lstat()
        except FileNotFoundError:
            return entries, directories, errors
        if (self.trash.resolve() != self.trash or not stat.S_ISDIR(root.st_mode)
                or is_trash_link(root)):
            raise ValueError("Thư mục thùng rác đã thay đổi. Hãy kiểm tra đường dẫn trong File Explorer.")

        pending = [self.trash]
        while pending:
            directory = pending.pop()
            try:
                if directory.resolve() != directory or is_trash_link(directory.lstat()):
                    raise OSError("Đường dẫn thư mục đã thay đổi.")
                children = list(directory.iterdir())
            except (OSError, RuntimeError) as error:
                errors.append(f"{directory.relative_to(self.trash)} · {error}")
                continue
            for path in children:
                try:
                    info = path.lstat()
                    if is_trash_directory(info) and not is_trash_link(info):
                        directories.append(path)
                        pending.append(path)
                    else:
                        item_id = trash_item_id(path.relative_to(self.trash), info)
                        entries[item_id] = path
                except OSError as error:
                    errors.append(f"{path.relative_to(self.trash)} · {error}")
        return entries, directories, errors

    def tracked_trash(self):
        tracked = {}
        for row in self.db.execute("""
            SELECT o.id, o.source, o.target, b.started
            FROM operations o JOIN batches b ON b.id = o.batch WHERE o.state = 'done'
        """):
            target = Path(row["target"])
            if target.is_relative_to(self.trash):
                tracked[target] = row
        return tracked

    def trash_listing(self):
        entries, _, errors = self.trash_inventory()
        tracked = self.tracked_trash()
        items = []
        for item_id, path in sorted(entries.items(), key=lambda item: (item[1].name.casefold(), item[1])):
            record = tracked.get(path)
            items.append({"id": item_id, "name": path.name, "location": str(path.relative_to(self.trash)),
                          "source": record["source"] if record else None,
                          "started": record["started"] if record else None})
        return {"items": items, "errors": errors[:MAX_ERRORS], "error_count": len(errors)}

    def purge_trash(self, selected=None):
        entries, directories, errors = self.trash_inventory()
        if selected is not None and not selected.issubset(entries):
            raise ValueError("Các mục đã chọn đã thay đổi. Bấm Làm mới và chọn lại tệp cần xóa.")
        tracked = self.tracked_trash()
        empty_directories = set()
        deleted = 0
        for item_id, path in entries.items():
            if selected is not None and item_id not in selected:
                continue
            try:
                relative = path.relative_to(self.trash)
                if path.parent.resolve() != path.parent:
                    raise OSError("Đường dẫn đã thay đổi.")
                info = path.lstat()
                if trash_item_id(relative, info) != item_id:
                    raise OSError("Mục này đã thay đổi. Hãy làm mới danh sách.")
                record = tracked.get(path)
                if record:
                    self.db.execute("UPDATE operations SET state = 'purging' WHERE id = ?", (record["id"],))
                removed = False
                try:
                    # Remove a directory link itself and leave its target intact.
                    if is_trash_directory(info):
                        path.rmdir()
                    else:
                        path.unlink()
                    removed = True
                finally:
                    if record:
                        state = "purged" if removed else "done"
                        self.db.execute("UPDATE operations SET state = ? WHERE id = ?", (state, record["id"]))
                deleted += 1
                empty_directories.update(parent for parent in path.parents if parent.is_relative_to(self.trash))
            except (OSError, RuntimeError) as error:
                errors.append(f"{path.relative_to(self.trash)} · {error}")

        for directory in reversed(directories):
            if selected is not None and directory not in empty_directories:
                continue
            try:
                if directory.resolve() != directory or is_trash_link(directory.lstat()):
                    raise OSError("Đường dẫn thư mục đã thay đổi.")
                directory.rmdir()
            except FileNotFoundError:
                continue
            except (OSError, RuntimeError) as error:
                if getattr(error, "errno", None) != errno.ENOTEMPTY:
                    errors.append(f"{directory.relative_to(self.trash)} · {error}")
        return {"deleted": deleted, "errors": errors[:MAX_ERRORS],
                "error_count": len(errors), "last": self.last_batch()}

    def finish_purge(self, operation, target):
        status = "done"
        try:
            target.lstat()
        except FileNotFoundError:
            status = "purged"
        except OSError:
            pass
        self.db.execute("UPDATE operations SET state = ? WHERE id = ?", (status, operation))

    def last_batch(self):
        batch = self.db.execute("""
            SELECT b.id, b.started, COUNT(*) AS total, SUM(o.state = 'done') AS remaining,
                SUM(o.state = 'restored') AS restored, SUM(o.state = 'purged') AS purged
            FROM batches b JOIN operations o ON b.id = o.batch
            WHERE o.state IN ('done', 'restored', 'purged') GROUP BY b.id ORDER BY b.id DESC LIMIT 1
        """).fetchone()
        return dict(batch) if batch else None

    def batch_history(self):
        return [dict(row) for row in self.db.execute("""
            SELECT b.id, b.started, COUNT(*) AS total,
                SUM(o.state = 'done') AS remaining,
                SUM(o.state = 'restored') AS restored,
                SUM(o.state = 'purged') AS purged,
                SUM(o.state = 'failed') AS failed
            FROM batches b JOIN operations o ON b.id = o.batch
            GROUP BY b.id ORDER BY b.id DESC
        """)]

    def batch_files(self, batch):
        validate_batch_id(batch)
        files = self.db.execute("""
            SELECT source, target, state FROM operations WHERE batch = ? ORDER BY id
        """, (batch,)).fetchall()
        if not files:
            raise ValueError("Không tìm thấy đợt dọn này trong lịch sử.")
        return [dict(row) | {"name": Path(row["source"]).name} for row in files]

    def recovery_messages(self):
        return [f"{Path(row['source']).name} · {row['message']}" for row in self.db.execute(
            "SELECT source, message FROM operations WHERE message IS NOT NULL ORDER BY id DESC LIMIT ?",
            (MAX_ERRORS,),
        )]

    def undo(self, batch, *, latest_only=True):
        validate_batch_id(batch)
        if latest_only:
            latest = self.last_batch()
            if not latest or latest["id"] != batch:
                raise ValueError("Lần dọn đã thay đổi. Hãy tải lại trang để xem trạng thái mới.")
        rows = self.db.execute(
            "SELECT * FROM operations WHERE batch = ? AND state = 'done' ORDER BY id DESC",
            (batch,),
        ).fetchall()
        if not rows:
            raise ValueError("Đợt dọn này không còn tệp để hoàn tác.")
        self.plan = None
        errors = []
        restored = 0
        for row in rows:
            original, target = Path(row["source"]), Path(row["target"])
            if not original.parent.is_dir():
                errors.append(f"{original.name} · Thư mục gốc không còn tồn tại.")
                continue
            expected = json.loads(row["result"])
            self.db.execute("UPDATE operations SET state = 'undoing', expected = ? WHERE id = ?",
                            (row["result"], row["id"]))
            message = self.run_transfer(row["id"], target, original, expected, "restored")
            if message:
                errors.append(f"{original.name} · {message}")
                continue
            restored += 1
            if target.is_relative_to(self.trash):
                try:
                    target.parent.rmdir()
                except OSError:
                    pass
        return {"restored": restored, "errors": errors[:MAX_ERRORS],
                "error_count": len(errors), "last": self.last_batch()}

    def run_transfer(self, operation, source, target, expected, completed):
        def record_target(value):
            self.db.execute("UPDATE operations SET result = ? WHERE id = ?",
                            (json.dumps(value), operation))

        try:
            transfer(source, target, expected, record_target)
        except (OSError, RuntimeError) as error:
            row = self.db.execute("SELECT * FROM operations WHERE id = ?", (operation,)).fetchone()
            if not self.reconcile(row, interrupted=False):
                return str(error)
        else:
            self.db.execute("UPDATE operations SET state = ?, message = NULL WHERE id = ?",
                            (completed, operation))
        return None

    def reconcile(self, operation, interrupted=True):
        undoing = operation["state"] == "undoing"
        source, target = Path(operation["source"]), Path(operation["target"])
        if undoing:
            source, target = target, source
        expected = json.loads(operation["expected"])
        result = json.loads(operation["result"]) if operation["result"] else None
        target_matches = result is not None and matches(target, result)
        finished = target_matches and not os.path.lexists(source)
        message = None
        if finished:
            status = "restored" if undoing else "done"
        else:
            status = "done" if undoing else "failed"
            if interrupted or target_matches:
                message = f"Kiểm tra hai vị trí sau khi thao tác dừng · {source} → {target}"
        retained = expected if undoing and not finished else result
        self.db.execute("UPDATE operations SET state = ?, result = ?, message = ? WHERE id = ?",
                        (status, json.dumps(retained), message, operation["id"]))
        return finished
