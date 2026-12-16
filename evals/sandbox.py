"""A temporary folder and database, so tests can run the real pipeline on made-up pages."""
import contextlib
import io
import os
import tempfile
from pathlib import Path

import psycopg
from psycopg import conninfo

import common
from ingest import collect, load, sync, tag

TEST_DB = "rag_test"
FILLER = " This paragraph only makes the page long enough to be collected by the pipeline."


@contextlib.contextmanager
def sandbox(section_levels: dict[str, str], path_levels: dict[str, str]):
    """Point every pipeline step at temporary data. Your own data isn't touched."""
    real = common.DATABASE_URL, tag.SECTION_TO_LEVEL, tag.PATH_LEVELS, load.load_model
    drop = f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"
    with psycopg.connect(real[0], autocommit=True) as admin:
        admin.execute(drop)
        admin.execute(f"CREATE DATABASE {TEST_DB}")

    home = Path.cwd()
    model = common.load_model()
    try:
        with tempfile.TemporaryDirectory() as folder:
            common.DATABASE_URL = conninfo.make_conninfo(real[0], dbname=TEST_DB)
            tag.SECTION_TO_LEVEL, tag.PATH_LEVELS = dict(section_levels), dict(path_levels)
            load.load_model = lambda: model  # load it once, not for every step
            os.chdir(folder)
            Path("data").mkdir()
            try:
                yield model
            finally:
                os.chdir(home)  # Windows can't delete the folder we are in
    finally:
        common.DATABASE_URL, tag.SECTION_TO_LEVEL, tag.PATH_LEVELS, load.load_model = real
        with psycopg.connect(real[0], autocommit=True) as admin:
            admin.execute(drop)


def write_page(section: str, name: str, text: str) -> None:
    page = collect.CONTENT_DIR / section / f"{name}.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(f"---\ntitle: {name}\n---\n\n## {name}\n\n{text}{FILLER}\n", encoding="utf-8")


def run_sync() -> str:
    """Run the real update, without the download. Returns the error, if it stopped."""
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            sync.update_database()
        except SystemExit as error:
            return str(error)
    return ""


class Checks:
    def __init__(self) -> None:
        self.failed = 0

    def __call__(self, name: str, passed: bool) -> None:
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
        self.failed += not passed

    def finish(self) -> None:
        if self.failed:
            raise SystemExit(f"\nFAILED: {self.failed} check(s).")
        print("\nAll checks passed.")
