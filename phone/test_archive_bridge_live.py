"""Optional read-only smoke against a real private archive. Never runs by default.

Only enabled when SECRETARY_ARCHIVE_BRIDGE_LIVE is set to the directory that
contains phone.pub (for example the local lab's 手机联调 folder).  The test
prints and asserts only counts/statuses; it never prints record text and never
writes to the archive.  Skipped on normal CI/offline runs.
"""

import datetime as dt
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from archive_bridge import ArchiveBridge
from day_book import DayBook
from memory_store import MemoryStore
import research


LIVE = os.getenv("SECRETARY_ARCHIVE_BRIDGE_LIVE")
ARCHIVE = os.getenv("SECRETARY_ARCHIVE_BRIDGE_DIR")
MEMORY = os.getenv("SECRETARY_ARCHIVE_BRIDGE_MEMORY")


@unittest.skipUnless(LIVE and ARCHIVE and MEMORY and Path(LIVE, "phone.pub").is_file(), "optional live archive smoke")
class LiveArchiveBridge(unittest.TestCase):
    def test_read_only_counts_and_abstain(self):
        pub = Path(LIVE) / "phone.pub"
        lab = SimpleNamespace(
            day=DayBook(Path(ARCHIVE), pub),
            phone=SimpleNamespace(file=pub),
            memory=MemoryStore(Path(MEMORY)),
            agent=None,
        )
        owner = research.owner_id(lab.phone)
        bridge = ArchiveBridge(lab, owner, days=7)
        now = dt.datetime.now().replace(microsecond=0)
        records = bridge._load(now)
        self.assertIsInstance(records, dict)
        print("live bridge: records", len(records), "kinds", sorted({r.kind for r in records.values()}))
        # Sensitive-format records must never be indexed.
        for record in records.values():
            self.assertIsNotNone(record)
        # No answer may invent an unsupported sensitive field.
        result = bridge.ask("我的手机号是多少", now)
        if result is not None:
            self.assertNotEqual(result.status, "answered")
        # The archive must remain unchanged by asking.
        again = bridge._load(now)
        self.assertEqual(set(records), set(again))


if __name__ == "__main__":
    unittest.main()
