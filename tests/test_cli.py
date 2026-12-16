import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def invoke(*args, data=b""):
    return subprocess.run(
        [sys.executable, "-I", "-B", str(ROOT / "hri.py"), "--json", *args],
        input=data, capture_output=True, timeout=10,
        env={**os.environ, "HARMONY_HDC": "intentionally-disabled"},
    )


class CLI(unittest.TestCase):
    def test_all_help(self):
        r = invoke("catalog")
        self.assertEqual(r.returncode, 0, r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(len(result["data"]),22)
        for row in result["data"]:
            r = invoke(row["name"], "--help")
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_reserved_and_malformed(self):
        for data in [b'{"op":"home","execute":true}',b'{"op":"swipe","params":{"plan_id":"x"}}',
                     b'{"op":"home","op":"tap"}',b'{"op":"call"}', b'{"op":"bad"}',b'[1]',
                     b'{"op":"home","value":NaN}',b'x'*(256*1024+1)]:
            r=invoke("call",data=data)
            self.assertEqual(r.returncode, 2,r.stderr)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],"INVALID_ARGUMENT")

    def test_preview_parity(self):
        p=json.loads(invoke("--device","dev-111111111111","swipe","--direction","left").stdout)
        q=json.loads(invoke("call",data=b'{"device":"dev-111111111111","op":"swipe","params":{"direction":"left"}}').stdout)
        self.assertEqual(p,q)
        self.assertTrue(p['data']['ready'])
        self.assertFalse(p['data']['device_contacted'])
        r=invoke("call","--plan-id",p['data']['plan_id'],"--execute",data=b'{"device":"dev-222222222222","op":"swipe","direction":"left"}')
        self.assertEqual(json.loads(r.stdout)["error"]["code"],"PLAN_CHANGED")

    def test_stream_and_example(self):
        r=invoke("run","--file",str(ROOT/"examples/scenario.json"),"--stream")
        item=json.loads(r.stdout)
        self.assertEqual(item['type'],'result')
        self.assertFalse(item['data']['device_contacted'])
        self.assertIn("expect",item['data']['operations'])
