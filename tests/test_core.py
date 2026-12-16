import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harmony_ri import VERSION, DeviceError, Recording, bridge, call, runtime
from harmony_ri.commands import MUTATING, SCENE_ONLY, catalog
from harmony_ri.communication import APP_DIR, PROTOCOL, decode_ack

NOW = 1700000000000
BUNDLE = "com.example.demo"


class MemoryDevice:
    """A minimal HDC transport with no access to a real target."""

    id = "dev-111111111111"

    def __init__(self):
        self.files = {}
        self.warnings = []
        self.sent = []
        self.bad_digest = False
        self.bad_bytes = False
        self.no_reply = False
        self.input = Mock()
        self.clock = Mock(return_value=NOW)
        self.tree = Mock()
        self.logs = Mock(return_value="")
        self.session = None

    def _hdc(self, *args, cwd=None, timeout=15):
        if args[:2] == ("shell", "sha256sum"):
            return (
                ("0" * 64 if self.bad_digest else hashlib.sha256(self.files[args[-1]]).hexdigest())
                + "  "
                + args[-1]
            )
        if args[0] == "shell" and args[-3:-1] == ("rm", "-f"):
            self.files.pop(args[-1], None)
            return ""
        if args[:2] == ("file", "send"):
            data = (Path(cwd) / args[-2]).read_bytes()
            self.files[args[-1]] = data
            self.sent.append(data)
            if "-b" in args:
                assert args[2:4] == ("-b", BUNDLE)
                assert args[-1].startswith(APP_DIR + "/hdev_req_")
                req = json.loads(data)
                r = dict(req, device_ms=NOW, status="ok", dropped=0, events=[])
                if req["action"] == "begin":
                    self.session = req["session"]
                if req["action"] == "end":
                    assert self.session == req["session"]
                    r["events"] = [
                        dict(
                            channel="OPERATION",
                            event="demo_view",
                            module="panel",
                            slot="3",
                            device_ms=NOW,
                            seq=1,
                            private="omitted",
                        )
                    ]
                if not self.no_reply:
                    self.files[args[-1].replace("_req_", "_ack_")] = json.dumps(r).encode()
        elif args[:2] == ("file", "recv"):
            if args[-2] not in self.files:
                raise DeviceError("HDC_FAILED", "pending")
            (Path(cwd) / args[-1]).write_bytes(b"broken" if self.bad_bytes else self.files[args[-2]])
        else:
            raise AssertionError("unknown request")
        return "FileTransfer finish"


def screen(show=False, copies=1):
    children = [{"attributes": {"id": "list", "bounds": "[10,50][90,150]"}} for _ in range(copies)]
    if show:
        children.append({"attributes": {"id": "third", "bounds": "[20,100][30,120]"}})
    return {"attributes": {"bounds": "[0,0][100,200]"}, "children": children}, [1, 2]


class OfflineCase(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.device = MemoryDevice()
        self.factory = Mock(return_value=self.device)
        for item in [
            patch("harmony_ri.runtime.pause"),
            patch.dict(
                os.environ, {"HARMONY_DEVICE_HOME": str(self.root / "legacy"), "HARMONY_RI_HOME": td.name}
            ),
            patch("harmony_ri.runtime.Device", self.factory),
        ]:
            item.start()
            self.addCleanup(item.stop)

    def approved(self, op, args=None, **kwargs):
        params = {**(args or {}), "device": self.device.id}
        proposal = call(op, params)
        self.assertTrue(proposal["ok"], proposal)
        plan = proposal["data"]["plan_id"]
        return call(op, dict(params, execute=True, plan_id=plan), **kwargs)


class Communication(OfflineCase):
    def test_roundtrip_byte_verification(self):
        events = []
        result = self.approved("roundtrip", {"payload": {"label": "中文 空格"}}, on_event=events.append)
        self.assertTrue(result["data"]["bytes_verified"])
        self.assertFalse(result["data"]["app_ack"])
        self.assertEqual([e["event"] for e in events], ["sent", "device_verified", "received"])
        self.assertEqual([e["seq"] for e in events], [1, 2, 3])
        self.assertEqual(json.loads(self.device.sent[0]), {"label": "中文 空格"})
        self.assertEqual(self.device.files, {})

    def test_preview_redacts_payload_and_no_files(self):
        result = call("roundtrip", {"payload": {"label": "PRIVATE_DEMO"}})
        self.assertTrue(result["data"]["preview"])
        self.assertNotIn("PRIVATE_DEMO", json.dumps(result))
        self.assertEqual(self.device.sent, [])

    def test_size_limit_before_run(self):
        r = call(
            "run",
            {
                "name": "large",
                "execute": True,
                "steps": [{"op": "back"}, {"op": "roundtrip", "payload": {"label": "中" * 30000}}],
            },
        )
        self.assertEqual(r["error"]["code"], "PAYLOAD_SIZE")
        self.device.input.assert_not_called()

    def test_checksum_mismatch_cleanup(self):
        self.device.bad_digest = True
        r = self.approved("roundtrip")
        self.assertEqual(r["error"]["code"], "DEVICE_MISMATCH")
        self.assertEqual(self.device.files, {})

    def test_readback_mismatch_cleanup(self):
        self.device.bad_bytes = True
        r = self.approved("roundtrip")
        self.assertEqual(r["error"]["code"], "RETURN_MISMATCH")
        self.assertEqual(self.device.files, {})

    def test_link_uses_fastest(self):
        with patch(
            "harmony_ri.communication.clock_sample",
            side_effect=[{"rtt_ms": 10, "offset_ms": 20}, {"rtt_ms": 4, "offset_ms": 12}],
        ):
            data = call("link", {"samples": 2})["data"]
        self.assertEqual(data["estimated_device_minus_host_ms"], 12)
        self.assertEqual(data["max_rtt_ms"], 10)

    def test_watch_repeat_does_not_hide_duplicates(self):
        line = '1700000000.000 I Demo: {"eventId":"demo_view","private":"raw"}'
        self.device.logs.side_effect = [line, line + "\n" + line, line + "\n" + line]
        res = call("watch", {"tag": "Demo", "samples": 3, "interval_ms": 50})
        self.assertEqual([len(i["events"]) for i in res["data"]["samples"]], [1, 1, 0])
        self.assertNotIn("raw", json.dumps(res))

    def test_watch_movement(self):
        self.device.tree.side_effect = [screen(), screen(True)]
        result = call("watch", {"id": "third", "samples": 2, "interval_ms": 50})
        self.assertTrue(result["data"]["samples"][1]["changed"])

    def test_swipe_until(self):
        self.device.tree.side_effect = [screen(), screen(True)]
        result = self.approved(
            "swipe_until",
            {"id": "third", "container_id": "list", "direction": "up", "interval_ms": 50},
        )
        self.assertEqual(result["data"]["swipes"], 1)
        self.device.input.assert_called_once_with("swipe", 50, 130, 50, 70, 1000)

    def test_no_swipe_if_visible(self):
        self.device.tree.return_value = screen(True)
        self.assertEqual(
            call("swipe_until", {"text": "test", "id": "third", "direction": "left"})["data"]["preview"], True
        )
        self.assertEqual(
            self.approved("swipe_until", {"id": "third", "direction": "left"})["data"]["swipes"], 0
        )
        self.device.input.assert_not_called()

    def test_limit_and_ambiguous_region(self):
        self.device.tree.return_value = screen()
        r = self.approved(
            "swipe_until",
            {"id": "third", "direction": "up", "max_swipes": 2, "interval_ms": 50},
        )
        self.assertEqual(r["error"]["code"], "TARGET_NOT_FOUND")
        self.assertEqual(self.device.input.call_count, 2)
        self.device.tree.return_value = screen(copies=2)
        r = self.approved("swipe", {"container_id": "list", "direction": "down"})
        self.assertEqual(r["error"]["code"], "CONTAINER_COUNT")
        self.assertEqual(self.device.input.call_count, 2)

    def test_message_requires_validated_fields(self):
        for fields in (
            {"action": "unknown"},
            {"action": "begin"},
            {"action": "ping", "session": "X"},
            {"action": "end", "session": ".. /x"},
            {"action": "ping", "bundle": "bad-path"},
        ):
            result = call("app_message", {"bundle": BUNDLE, **fields})
            self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        self.assertFalse(self.device.sent)

    def test_invalid_ack(self):
        request = dict(protocol=PROTOCOL, session="case01", action="end", request_id="abc")
        for field in request:
            with self.assertRaises(DeviceError) as cm:
                decode_ack(json.dumps({**request, field: "wrong"}).encode(), request)
            self.assertEqual(cm.exception.error["code"], "ACK_MISMATCH")
        with self.assertRaises(DeviceError) as cm:
            decode_ack(
                json.dumps(
                    dict(request, status="ok", device_ms=NOW, dropped=0, events=[{"seq": 2}])
                ).encode(),
                request,
            )
        self.assertEqual(cm.exception.error["code"], "BAD_EVENT")

    def test_busy_does_not_retry(self):
        request = dict(protocol=PROTOCOL, session="case01", action="begin", request_id="abc")
        with self.assertRaises(DeviceError) as cm:
            decode_ack(json.dumps(dict(request, status="busy")).encode(), request)
        self.assertEqual(cm.exception.error["reason"], "busy")

    def test_timeout_never_resends(self):
        self.device.no_reply = True
        with patch("harmony_ri.communication.time.monotonic", side_effect=[0, 0, 0, 0, 1]):
            result = self.approved("app_message", {"action": "ping", "bundle": BUNDLE, "timeout_ms": 500})
        self.assertEqual(result["error"]["code"], "APP_TIMEOUT")
        self.assertEqual(len(self.device.sent), 1)
        self.assertEqual(self.device.files, {})

    def test_hook_captures_even_if_step_fails(self):
        self.device.tree.return_value = screen()
        r = self.approved(
            "run",
            {"name": "app", "app_bundle": BUNDLE, "steps": [{"op": "tap", "id": "absent"}]},
        )
        self.assertEqual(r["error"]["code"], "TARGET_COUNT")
        ack = json.loads((Path(r["error"]["directory"]) / "app-events.json").read_bytes())
        self.assertTrue(ack["app_ack"])
        self.assertNotIn("omitted", json.dumps(ack))
        self.assertEqual(ack["delivery"], "unknown")
        self.assertEqual(ack["events"][0]["event"], "demo_view")
        self.assertEqual([json.loads(d)["action"] for d in self.device.sent], ["begin", "end"])
        self.assertEqual(self.device.files, {})


class Contract(OfflineCase):
    def test_catalogue_and_offline_previews(self):
        examples = {
            "tap": {"text": "demo_private"},
            "swipe": {"direction": "up"},
            "swipe_until": {"id": "third", "direction": "down"},
            "drag": {"x1": 10, "x2": 20, "y1": 50, "y2": 60},
            "back": {},
            "home": {},
            "launch": {"bundle": BUNDLE, "ability": "EntryAbility"},
            "input": {"value": "demo_private"},
            "roundtrip": {"payload": {"arbitrary": "demo_private"}},
            "app_message": {"bundle": BUNDLE, "action": "poll", "session": "demo_private"},
            "run": {
                "name": "demo",
                "log_tag": "TEST",
                "log_keyword": "demo_private",
                "steps": [{"op": "input", "value": "demo_private"}, {"op": "expect", "text": "demo_private"}],
            },
        }
        self.assertEqual(set(examples), MUTATING)
        manifest = Path(__file__).resolve().parents[1] / "package.json"
        self.assertEqual(VERSION, json.loads(manifest.read_bytes())["version"])
        self.assertEqual(len(catalog()), 22)
        self.assertEqual(SCENE_ONLY, {"mark", "wait", "expect"})
        for tool in catalog():
            op = tool["name"]
            self.assertNotIn(op, SCENE_ONLY)
            self.assertEqual(tool["mutating"], op in MUTATING)
            self.assertEqual("execute" in tool["inputSchema"]["properties"], op in MUTATING)
            self.assertEqual("plan_id" in tool["inputSchema"]["properties"], op in MUTATING)
        for op, params in examples.items():
            with self.subTest(op=op):
                result = call(op, params)
                self.assertNotIn("demo_private", json.dumps(result))
                self.assertTrue(result["ok"], result)
                data = result["data"]
                self.assertTrue(data["preview"])
                self.assertFalse(data["device_contacted"])
                self.assertFalse(data["ready"])
                self.assertRegex(data["plan_id"], r"^[0-9a-f]{64}$")
                self.assertEqual(data["operations"], [s["op"] for s in data["steps"]])
                self.assertEqual(
                    call(op, {**params, "execute": True, "plan_id": data["plan_id"]})["error"]["code"],
                    "PREVIEW_REQUIRED",
                )
                self.assertEqual(
                    call(op, {**params, "device": self.device.id, "execute": True})["error"]["code"],
                    "PREVIEW_REQUIRED",
                )
        self.factory.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_authorization_binds_target_version_order_and_hidden_values(self):
        steps = [{"op": "input", "value": "first"}, {"op": "back"}]
        p = {"device": self.device.id, "name": "demo", "steps": steps}
        plan = call("run", p)["data"]["plan_id"]
        self.assertEqual(plan, call("run", dict(reversed(list(p.items()))))["data"]["plan_id"])
        for changes in (
            {"device": "dev-000000000000"},
            {"name": "changed"},
            {"steps": steps[::-1]},
            {"steps": [{"op": "input", "value": "second"}, steps[1]]},
        ):
            response = call("run", dict(p, **changes, execute=True, plan_id=plan))
            self.assertEqual(response["error"]["code"], "PLAN_CHANGED")
        with patch("harmony_ri.runtime.VERSION", VERSION + "-other"):
            self.assertEqual(
                call("run", dict(p, execute=True, plan_id=plan))["error"]["code"], "PLAN_CHANGED"
            )
        self.factory.assert_not_called()

    def test_rejects_bad_calls_before_device_lookup(self):
        for op, params in (
            ("shell", {}),
            ("../../program", {}),
            ([], {}),
            ("mark", {"label": "demo"}),
            ("info", {"execute": True}),
            ("devices", {"device": self.device.id}),
            ("input", {"value": "foo;bar"}),
            ("home", {"execute": 1}),
            ("back", {"plan_id": "1" * 63}),
            ("launch", {"bundle": "com.example;bad", "ability": "A"}),
            ("launch", {"bundle": BUNDLE, "ability": "a/b"}),
            ("logs", {"tag": "-x"}),
            ("logs", {"tag": "test\n"}),
            ("logs", {"tag": "x", "since_ms": 2, "until_ms": 1}),
            ("find", {"text": " "}),
            ("find", {"text": "abc\0x"}),
            ("tap", {"x": True, "y": 10}),
            ("tap", {"id": "third", "x": 3, "y": 8}),
            ("drag", {"x1": 0, "x2": 0, "y1": 0, "y2": 0}),
            ("swipe", {"direction": "up", "x1": 0}),
            ("screenshot", {"path": "/tmp/out"}),
            ("roundtrip", {"path": "foo"}),
            ("roundtrip", {"payload": {"a": float("nan")}}),
            ("run", {"name": "demo", "steps": []}),
        ):
            with self.subTest(op=op):
                self.assertEqual(call(op, params)["error"]["code"], "INVALID_ARGUMENT")
        self.factory.assert_not_called()

    def test_bad_last_step_blocks_entire_scene(self):
        for step in (
            {"op": "run", "name": "demo", "steps": [{"op": "tap", "x": 1, "y": 2}]},
            {"op": "app_message", "bundle": BUNDLE, "action": "ping"},
            {"op": "tap", "x": 1, "y": 2, "execute": True},
            {"op": "home", "device": self.device.id},
            {"op": "home", "plan_id": "0" * 64},
            {"op": "back", "args": []},
            {"op": "shell", "cmd": "pwd"},
            {"op": "screenshot", "output": "x"},
            {"op": "expect"},
            {"op": "expect", "bundle": BUNDLE},
            {"op": "expect", "id": "x", "count": False},
            {"op": "expect", "id": "x", "count": 0, "enabled": False},
            {"op": "expect", "id": "x", "count": 2, "bounds": [1, 2, 3, 4]},
            {"op": "expect", "id": "x", "bounds": [1, 2, True, 3]},
            {"op": "expect", "id": "x", "bounds": [3, 2, 1, 4]},
        ):
            with self.subTest(step=step):
                answer = call("run", {"name": "test", "steps": [{"op": "back"}, step]})
                self.assertEqual(answer["error"]["code"], "INVALID_ARGUMENT")
                self.assertEqual(answer["error"]["step"], 2)
        self.factory.assert_not_called()

    def test_mutation_after_preview_does_not_change_running_plan(self):
        p = {"name": "test", "steps": [{"op": "home"}, {"op": "back"}]}

        def progress(event):
            if event["event"] == "run_started":
                p["steps"][1] = {"op": "home"}

        result = self.approved("run", p, on_event=progress)
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            [c.args for c in self.device.input.call_args_list], [("keyEvent", "Home"), ("keyEvent", "Back")]
        )

    def test_recording_does_not_authorize_actions(self):
        with self.assertRaises(DeviceError):
            Recording("test", app_bundle=BUNDLE)
        self.factory.assert_not_called()
        with Recording("demo") as rec:
            rec.mark("start")
            with self.assertRaises(DeviceError):
                rec.step("back")
        self.device.input.assert_not_called()

    def test_legacy_device_lock_and_release(self):
        with runtime.exclusive(self.device):
            self.assertTrue((self.root / "legacy" / "locks" / (self.device.id + ".lock")).is_file())
            self.assertEqual(self.approved("home")["error"]["code"], "DEVICE_BUSY")
        self.assertTrue(self.approved("home")["ok"])
        self.device.input.assert_called_once_with("keyEvent", "Home")


def panel(copies=1, enabled=True):
    node = {
        "id": "confirm",
        "type": "Button",
        "bounds": "[10,20][40,60]",
        "enabled": enabled,
        "text": "secret_demo",
    }
    return {
        "attributes": {"bounds": "[0,0][100,200]", "bundleName": BUNDLE},
        "children": [{"attributes": node.copy()} for _ in range(copies)],
    }, [1, 2]


class Scene(OfflineCase):
    def test_precise_expect_and_redacted_evidence(self):
        self.device.tree.return_value = panel()
        steps = [
            {"op": "mark", "label": "start"},
            {"op": "wait", "ms": 10},
            {
                "op": "expect",
                "id": "confirm",
                "type": "Button",
                "bundle": BUNDLE,
                "text": "secret_demo",
                "enabled": True,
                "bounds": [10, 20, 40, 60],
            },
            {"op": "expect", "id": "absent", "count": 0},
            {"op": "find", "text": "secret_demo", "include_text": True},
            {"op": "tap", "text": "secret_demo", "mode": "double"},
            {"op": "input", "value": "secret_demo"},
        ]
        events = []
        answer = self.approved("run", {"name": "test", "steps": steps}, on_event=events.append)
        self.assertTrue(answer["ok"], answer)
        data = answer["data"]
        self.assertEqual(data["execution"], "completed")
        self.assertFalse(data["preview"])
        self.assertTrue(data["device_contacted"])
        self.assertEqual(data["steps"], len(steps))
        self.assertEqual([e["op"] for e in events if e["event"] == "step_started"], [s["op"] for s in steps])
        self.assertEqual(
            [c.args for c in self.device.input.call_args_list],
            [("doubleClick", 25, 40), ("text", "secret_demo")],
        )
        self.assertNotIn("secret_demo", json.dumps([answer, events]))
        for filename in self.root.rglob("*.json*"):
            self.assertNotIn("secret_demo", filename.read_text(encoding="utf-8"))

    def test_assertion_failure_stops_before_next_input(self):
        for screen_data, extra, field in (
            (panel(0), {}, "count"),
            (panel(2), {}, "count"),
            (panel(), {"bounds": [10, 21, 40, 60]}, "bounds"),
            (panel(enabled=False), {"enabled": True}, "enabled"),
            (panel(), {"count": 0}, "count"),
        ):
            with self.subTest(field=field):
                self.device.tree.return_value = screen_data
                steps = [
                    {"op": "mark", "label": "start"},
                    {"op": "expect", "id": "confirm", **extra},
                    {"op": "home"},
                ]
                result = self.approved("run", {"name": "test", "steps": steps})
                self.assertEqual(result["error"]["code"], "EXPECT_FAILED")
                self.assertEqual(result["error"]["fields"], [field])
                self.assertEqual(result["error"]["step"], 2)
                out = Path(result["error"]["directory"])
                self.assertEqual(len((out / "trace.jsonl").read_bytes().splitlines()), 2)
                self.assertEqual(json.loads((out / "summary.json").read_bytes())["execution"], "failed")
        self.device.input.assert_not_called()

    def test_unknown_enabled_cannot_satisfy_either_assertion(self):
        tree = panel()
        del tree[0]["children"][0]["attributes"]["enabled"]
        self.device.tree.return_value = tree
        for value in (True, False):
            steps = [{"op": "expect", "id": "confirm", "enabled": value}, {"op": "home"}]
            result = self.approved("run", {"name": "test", "steps": steps})
            self.assertEqual(result["error"]["fields"], ["enabled"])
        self.device.input.assert_not_called()

    def test_unique_visible_tap_only(self):
        for tree, params, code in (
            (panel(2), {"id": "confirm"}, "TARGET_COUNT"),
            (panel(enabled=False), {"id": "confirm"}, "DISABLED"),
            (panel(), {"x": 100, "y": 5}, "OUT_OF_BOUNDS"),
            (({}, [1, 2]), {"id": "confirm"}, "BAD_TREE"),
        ):
            self.device.tree.return_value = tree
            self.assertEqual(self.approved("tap", params)["error"]["code"], code)
        self.device.input.assert_not_called()

    def test_literal_swipe_directions(self):
        self.device.tree.return_value = panel()
        expected = {
            "left": (80, 100, 20, 100),
            "right": (20, 100, 80, 100),
            "up": (50, 160, 50, 40),
            "down": (50, 40, 50, 160),
        }
        for direction, coords in expected.items():
            result = self.approved("swipe", {"direction": direction, "speed": 700})
            self.assertTrue(result["ok"], result)
            self.device.input.assert_called_with("swipe", *coords, 700)

    def test_device_error_is_not_retried(self):
        self.device.input.side_effect = DeviceError("TIMEOUT", "timeout")
        answer = self.approved("run", {"name": "test", "steps": [{"op": "back"}, {"op": "home"}]})
        self.assertEqual(answer["error"]["step"], 1)
        self.assertEqual(answer["error"]["code"], "TIMEOUT")
        self.device.input.assert_called_once_with("keyEvent", "Back")

    def test_hilog_window_pseudonyms_and_missing_evidence(self):
        self.device.logs.return_value = (
            "1699999999.999 D TEST: event=old\n"
            "1700000000.000 D TEST: event=new requestId=secret_demo x=secret_demo\n"
            "1700000000.001 D TEST: event=next"
        )
        result = self.approved(
            "run", {"name": "test", "log_tag": "TEST", "steps": [{"op": "mark", "label": "test"}]}
        )
        self.assertEqual(result["data"]["log_status"], "unverified")
        evidence = json.loads((Path(result["data"]["directory"]) / "hilog.json").read_bytes())
        self.assertNotIn("secret_demo", json.dumps(evidence))
        self.assertEqual(len(evidence["entries"]), 1)
        fields = evidence["entries"][0]["fields"]
        self.assertEqual(fields["event"], "new")
        self.assertRegex(fields["requestId"], r"^h:[a-f0-9]{16}$")
        self.device.logs.return_value = ""
        result = self.approved("run", {"name": "test", "log_tag": "TEST", "steps": [{"op": "back"}]})
        self.assertEqual(result["error"]["code"], "NO_LOG_EVIDENCE")


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.device = bridge.Device.__new__(bridge.Device)
        self.device._shell = Mock(return_value="No Error")

    def test_no_error_is_exact_success(self):
        self.device.input("click", 10, 20)
        self.device._shell.assert_called_once_with("uitest", "uiInput", "click", 10, 20)
        for reply in ("", "No Error\nerror: unknown", "error", "unknown", "not successful"):
            self.device._shell.return_value = reply
            with self.assertRaises(DeviceError):
                self.device.input("keyEvent", "Back")

    def test_driver_rejects_untrusted_argv_before_shell(self):
        for args in (
            ("keyEvent", "Back;"),
            ("text", "bad\n"),
            ("click", "1", 2),
            ("shell", "noop"),
            ("drag", 0, 1, 2, 3, 1),
        ):
            with self.assertRaises(DeviceError):
                self.device.input(*args)
        with self.assertRaises(DeviceError):
            self.device.logs("-bad", 1)
        with self.assertRaises(DeviceError):
            self.device.launch("foo.bar", "foo/bar")
        self.device._shell.assert_not_called()

    def test_safe_binary_and_device_discovery(self):
        with patch.dict(os.environ, {"HARMONY_HDC": "hdc"}), patch("harmony_ri.bridge.subprocess.run") as run:
            with self.assertRaises(DeviceError):
                bridge.locate()
            run.assert_not_called()
        raw = "serial001 USB Connected\nserial002 USB Offline\n-x USB Connected\n"
        with (
            patch("harmony_ri.bridge.locate", return_value="fixture"),
            patch("harmony_ri.bridge.invoke", return_value=raw),
        ):
            result = call("devices")
        self.assertEqual(result["data"]["devices"], [bridge.ref("serial001")])
        self.assertNotIn("serial", json.dumps(result))

    def test_transport_failure_is_not_silently_accepted(self):
        response = Mock(stdout=b"No Error", stderr=b"", returncode=0)
        with patch("harmony_ri.bridge.subprocess.run", return_value=response) as run:
            self.assertEqual(bridge.invoke("fixture", "-v"), "No Error")
            self.assertFalse(run.call_args.kwargs["shell"])
            response.stderr = b"[Fail] secret_demo"
            with self.assertRaises(DeviceError) as err:
                bridge.invoke("fixture", "-v")
            self.assertNotIn("secret_demo", str(err.exception))

    def test_reject_ambiguous_ack_and_unexpected_ping_results(self):
        req = dict(protocol=PROTOCOL, request_id="a", action="ping", session="", expires_ms=NOW + 1)
        ack = dict(req, status="ok", device_ms=NOW, dropped=0, events=[])
        valid = json.dumps(ack).encode()
        self.assertTrue(decode_ack(valid, req)["app_ack"])
        for raw in (b'{"status":"busy",' + valid[1:], json.dumps(dict(ack, dropped=2)).encode()):
            with self.assertRaises(DeviceError) as err:
                decode_ack(raw, req)
            self.assertEqual(err.exception.error["code"], "BAD_ACK")

    def test_debug_hook_ack_is_correlated_bounded_and_filtered(self):
        req = dict(protocol=PROTOCOL, request_id="a", action="poll", session="demo", expires_ms=NOW + 1)
        event = dict(
            seq=2, device_ms=NOW, channel="H5", event="view", module="demo", slot="1", text="secret_demo"
        )
        ack = dict(req, status="ok", device_ms=NOW, dropped=1, events=[event])
        self.assertNotIn("secret_demo", json.dumps(decode_ack(json.dumps(ack).encode(), req)))
        for overrides, code in (
            ({"device_ms": NOW + 1}, "APP_TIMEOUT"),
            ({"events": [event] * 129}, "BAD_ACK"),
            ({"events": [dict(event, device_ms=NOW + 1)]}, "BAD_EVENT"),
            ({"events": [dict(event, seq=3)]}, "BAD_EVENT"),
            ({"events": [dict(event, channel="UNKNOWN")]}, "BAD_EVENT"),
            ({"events": [dict(event, slot="a/b")]}, "BAD_EVENT"),
        ):
            with self.assertRaises(DeviceError) as err:
                decode_ack(json.dumps({**ack, **overrides}).encode(), req)
            self.assertEqual(err.exception.error["code"], code)
