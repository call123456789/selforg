import hashlib
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

from dataset.download import fetch


class DatasetDownloadTests(unittest.TestCase):
    def test_tls_fallback_still_checks_pinned_hash_and_publishes_atomically(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / 'source.bin'
            payload = b'pinned content'
            def curl(argv, **kwargs):
                Path(argv[argv.index('--output') + 1]).write_bytes(payload)
                return SimpleNamespace(returncode=0)
            with patch('dataset.download.urlopen', side_effect=URLError('TLS failed')), \
                 patch('dataset.download.shutil.which', return_value='/usr/bin/curl'), \
                 patch('dataset.download.subprocess.run', side_effect=curl):
                fetch('fixture', ['https://example.invalid/data'], target, hashlib.sha256(payload).hexdigest())
                self.assertEqual(target.read_bytes(), payload)
                target.unlink()
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    fetch('fixture', ['https://example.invalid/data'], target, 'bad-hash')
                self.assertFalse(target.exists())
                self.assertEqual(list(Path(td).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
