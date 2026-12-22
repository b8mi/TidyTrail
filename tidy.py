import argparse
import json
import shutil
from collections import defaultdict
from pathlib import Path

CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico", ".tiff", ".heic"},
    "Documents": {".pdf", ".docx", ".doc", ".txt", ".pptx", ".xlsx", ".csv", ".rtf", ".odt", ".md"},
    "Videos": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv", ".m4v"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma"},
    "Code": {".py", ".js", ".html", ".css", ".java", ".cpp", ".json", ".c", ".cs", ".ts", ".xml", ".sql"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".tar.gz", ".tar.bz2", ".tar.xz"},
    "Fonts": {".ttf", ".otf", ".woff", ".woff2"},
    "Executables": {".exe", ".msi", ".apk", ".appimage"},
    "3D Models": {".obj", ".fbx", ".stl", ".blend", ".gltf", ".glb"}
}

HISTORY_FILE = ".tidytrail-undo.json"


def file_extension(file):
    name = file.name.lower()

    compound_extensions = (".tar.gz", ".tar.bz2", ".tar.xz")

    for extension in compound_extensions:
        if name.endswith(extension):
            return extension

    return file.suffix.lower()


def category_for(file):
    extension = file_extension(file)

    for category, extensions in CATEGORIES.items():
        if extension in extensions:
            return category

    return "Other"


def format_size(size):
    value = float(size)

    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1024 or unit == "PB":
            return f"{value:.2f} {unit}"
        value = value / 1024


def occupied(path):
    return path.exists() or path.is_symlink()


def is_eligible(source):
    if source.name in (HISTORY_FILE, HISTORY_FILE + ".tmp"):
        return False

    if source.is_file() and not source.is_symlink():
        return Path(__file__).resolve() != source.resolve()

    return False


def validate_directory(directory):
    if directory.is_symlink():
        raise ValueError("Symbolic link destination.")

    if directory.exists() and not directory.is_dir():
        raise ValueError("Destination is not a directory.")


def available_path(destination, reserved):
    extension = file_extension(destination)
    number = 1
    candidate = destination

    if not extension:
        stem, suffix = destination.name, ""
    else:
        stem = destination.name[:-len(extension)]
        suffix = destination.name[-len(extension):]

    while occupied(candidate) or candidate in reserved:
        candidate = destination.with_name(f"{stem} ({number}){suffix}")
        number += 1

    reserved.add(candidate)
    return candidate


def signature(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def load_history(folder):
    history = folder / HISTORY_FILE

    if history.is_symlink():
        raise ValueError("Unsafe history file.")

    if not history.exists():
        return []

    records = json.loads(history.read_text(encoding="utf-8"))

    if not isinstance(records, list):
        raise ValueError("Invalid undo history.")

    return records


def save_history(folder, records):
    temporary = folder / (HISTORY_FILE + ".tmp")
    history = folder / HISTORY_FILE

    if history.is_symlink() or occupied(temporary):
        raise ValueError("Unsafe history file location.")

    try:
        with temporary.open("x", encoding="utf-8") as file:
            json.dump(records, file, indent=2)

        temporary.replace(history)

    finally:
        if temporary.is_file() and not temporary.is_symlink():
            temporary.unlink(missing_ok=True)


def create_record(folder, source, target):
    return {
        "original": str(source.relative_to(folder)),
        "organized": str(target.relative_to(folder)),
        "signature": signature(source)
    }


def record_paths(folder, record):
    if not isinstance(record, dict):
        raise ValueError("Invalid undo entry.")

    original = Path(record["original"])
    organized = Path(record["organized"])

    if original.is_absolute() or organized.is_absolute():
        raise ValueError("Invalid recorded path.")

    if len(original.parts) != 1 or len(organized.parts) != 2:
        raise ValueError("Invalid recorded location.")

    if ".." in original.parts or ".." in organized.parts:
        raise ValueError("Unsafe recorded path.")

    if organized.parts[0] not in [*CATEGORIES, "Other"]:
        raise ValueError("Unknown category.")

    target = folder / original
    source = folder / organized

    validate_directory(source.parent)

    if source.is_symlink() or target.is_symlink():
        raise ValueError("Symbolic links are not supported.")

    return source, target


def build_plan(folder, selected_category=None):
    skipped = []
    plan = []
    reserved = set()

    for source in sorted(folder.iterdir()):
        try:
            if not is_eligible(source):
                continue

            category = category_for(source)

            if not selected_category or selected_category == category:
                directory = folder / category
                validate_directory(directory)

                target = available_path(directory / source.name, reserved)
                size = source.stat().st_size
                plan.append((source, target, category, size))

        except (OSError, ValueError) as error:
            skipped.append((source.name, str(error)))

    return plan, skipped


def print_summary(plan):
    statistics = defaultdict(lambda: {"count": 0, "size": 0})

    for item in plan:
        _, _, category, size = item
        statistics[category]["size"] += size
        statistics[category]["count"] += 1

    print("\nCATEGORY BREAKDOWN")
    print("-" * 50)

    for category, data in sorted(statistics.items()):
        print(f"{category:<18} {data['count']:>5} files  {format_size(data['size']):>10}")

    print("-" * 50)
    print(f"Total files: {len(plan)}")
    print(f"Total size: {format_size(sum(item[3] for item in plan))}")

    if plan:
        largest = max(plan, key=lambda item: item[3])
        print(f"Largest file: {largest[0].name} ({format_size(largest[3])})")


def apply_move(folder, source, target, reserved, records):
    validate_directory(target.parent)
    target.parent.mkdir(exist_ok=True)

    if occupied(target):
        target = available_path(target, reserved)

    record = create_record(folder, source, target)
    save_history(folder, records + [record])
    shutil.move(str(source), str(target))
    records.append(record)
    return target


def organize(folder, apply=False, selected_category=None):
    folder = Path(folder).resolve()
    plan, skipped = build_plan(folder, selected_category)

    records = []
    completed = []
    reserved = {item[1] for item in plan}

    print("\nAPPLY MODE" if apply else "\nPREVIEW MODE")
    print("-" * 50)

    if apply and plan and load_history(folder):
        print("Warning: this operation replaces the previous undo history.")

        if input("Continue? [y/N]: ").strip().lower() not in ("y", "yes"):
            return

    for source, target, category, size in plan:
        try:
            if apply:
                target = apply_move(folder, source, target, reserved, records)

            completed.append((source, target, category, size))
            print(f"{source.name} -> {target.relative_to(folder)}")

        except (OSError, ValueError, shutil.Error) as error:
            skipped.append((source.name, str(error)))

            if apply:
                print("Stopped to preserve the undo history.")
                break

    print_summary(completed)

    for name, reason in skipped:
        print(f"Skipped {name}: {reason}")

    if not apply:
        print("\nPreview finished. No files were moved.")
    else:
        print(f"\n{len(completed)} file(s) organized.")

        if records:
            print('Restore using: python tidy.py "FOLDER" --undo')


def restore_record(folder, record):
    source, target = record_paths(folder, record)

    if not occupied(source) and target.is_file():
        if record["signature"] != signature(target):
            raise ValueError("Original file has changed.")
        return target, False

    if not source.is_file():
        raise ValueError("Organized file is missing.")
    if occupied(target):
        raise ValueError("Original location is occupied.")
    if record["signature"] != signature(source):
        raise ValueError("Organized file has changed.")

    shutil.move(str(source), str(target))
    return target, True


def undo(folder):
    folder = Path(folder).resolve()
    records = load_history(folder)

    if not records:
        print("No previous organization found.")
        return

    remaining = records.copy()
    restored = 0

    for index in range(len(records) - 1, -1, -1):
        try:
            record = records[index]

            target, moved = restore_record(folder, record)
            restored += int(moved)

            remaining.pop(index)
            save_history(folder, remaining)

            print(f"Restored: {target.name}")

        except (OSError, ValueError, KeyError, TypeError, shutil.Error) as error:
            print(f"Skipped undo entry: {error}")

    print(f"\n{restored} file(s) restored.")
    print(f"{len(remaining)} unresolved undo entries.")

    if not remaining:
        print("Undo completed.")


def main():
    parser = argparse.ArgumentParser(description="Organize files by type.")
    parser.add_argument("folder", type=Path)

    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--apply", action="store_true")
    modes.add_argument("--undo", action="store_true")

    parser.add_argument("--category", choices=[*CATEGORIES, "Other"])

    args = parser.parse_args()

    if not args.folder.is_dir():
        parser.error("Folder does not exist.")

    if args.undo and args.category:
        parser.error("--category cannot be combined with --undo.")

    try:
        if args.undo:
            undo(args.folder)
        else:
            organize(args.folder, args.apply, args.category)

    except (OSError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
