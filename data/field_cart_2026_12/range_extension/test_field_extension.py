import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from field_extension import sha, verify


class SupplementalVerificationTests(unittest.TestCase):
    def test_independent_member_hash_and_extraction_safety(self):
        with tempfile.TemporaryDirectory() as temp:
            dest=Path(temp)
            archive=dest/"test.zip"
            index=dest/"test.sha256.json"
            for member in ("radar-field-data/cart/record/CH1.bin","../CH1.bin"):
                with zipfile.ZipFile(archive,"w") as output:
                    output.writestr(member,b"scope bytes")
                item=dict(member=member,bytes=11,sha256=hashlib.sha256(b"scope bytes").hexdigest())
                manifest=dict(archive=archive.name,archive_sha256=sha(archive),files=[item])
                index.write_text(json.dumps(manifest))
                if ".." in member:
                    with self.assertRaisesRegex(ValueError,"Invalid extraction path"):
                        verify(index)
                else:
                    self.assertEqual(verify(index),manifest)
                    item["sha256"]="0"*64
                    index.write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError,"Member hash differs"):
                        verify(index)
