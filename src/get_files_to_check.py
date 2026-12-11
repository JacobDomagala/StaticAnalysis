import argparse
import os
import shlex
from pathlib import Path


def select_files(directory, excludes, selected, lang, includes=None):
    """Return each input as a distinct path. None selects the entire checkout."""
    root = Path(directory).resolve()
    excluded = [
        root / "build",
        *((root / p).resolve() for p in shlex.split(excludes or "")),
    ]
    included = [(root / p).resolve() for p in shlex.split(includes or "")]
    extensions = {
        "c++": (".h", ".hpp", ".hcc", ".c", ".cc", ".cpp", ".cxx"),
        "python": (".py",),
    }[lang]
    candidates = root.rglob("*.*") if selected is None else (root / p for p in selected)
    files = []
    for path in candidates:
        path = path.resolve()
        if (
            path.suffix not in extensions
            or not path.is_file()
            or not path.is_relative_to(root)
        ):
            continue
        if any(path.is_relative_to(prefix) for prefix in excluded):
            continue
        if not included or any(path.is_relative_to(prefix) for prefix in included):
            files.append(os.fspath(path))
    return sorted(files)


def get_files_to_check(
    directory_in, excludes_in, preselected_files, lang, include_dirs_in=None
):
    """Compatibility interface for callers consuming a space-separated list."""
    if isinstance(preselected_files, str):
        preselected_files = preselected_files.split()
    return " ".join(
        select_files(
            directory_in, excludes_in, preselected_files or None, lang, include_dirs_in
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-exclude", help="Exclude prefix", required=False)
    parser.add_argument(
        "-include", help="Directories to include (space separated)", required=False
    )
    parser.add_argument(
        "-preselected", help="Preselected files", default="", required=False
    )
    parser.add_argument("-dir", help="Source directory", required=True)
    parser.add_argument("-lang", help="Programming language", required=True)

    args = parser.parse_args()

    print(
        get_files_to_check(
            args.dir, args.exclude, args.preselected.split(), args.lang, args.include
        )
    )
