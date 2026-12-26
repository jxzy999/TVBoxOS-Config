"""No device, socket or emulator is needed. Every adb invocation is intercepted."""

import json
import os
import unittest
from contextlib import ExitStack
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest.mock import Mock, patch

from . import emulator as driver

SERIAL = "emulator-5544"
SESSION = dict(type="session", run="test", app="1.1.5", api=23)
NEW = [SESSION, dict(type="first_frame", run="test", t=15)]
OLD = [dict(SESSION, run="old")]


class Handler:
    def do_GET(self):
        self.allowed = True


def dump(resource, text="", bounds="[1,2][51,66]", copies=1):
    tag = (
        f'<node package="{driver._PACKAGE}" resource-id="{driver._PACKAGE}:id/{resource}" '
        f'text="{text}" enabled="true" clickable="{"true" if resource == "tvPlay" else "false"}" '
        f'bounds="{bounds}"/>'
    )
    return (
        "<?xml version='1.0'?><hierarchy>"
        + tag * copies
        + "</hierarchy>UI hierchary dumped to: /proc/self/fd/1"
    ).encode()


class DriverTest(unittest.TestCase):
    def setUp(self):
        self.server = SimpleNamespace(
            RequestHandlerClass=Handler,
            server_address=("127.0.0.1", 18710),
            serve_forever=Mock(),
            shutdown=Mock(),
            server_close=Mock(),
        )
        self.bundle = SimpleNamespace(
            base=driver._BASE,
            title="离线 & 样片",
            fetchers=[SimpleNamespace(online=False)],
            events=[],
            server=Mock(return_value=self.server),
        )
        self.props = {
            ("shell", "getprop", "ro.kernel.qemu"): b"1\r\n",
            ("shell", "getprop", "ro.build.version.sdk"): b"23\r\n",
            ("shell", "ip", "route"): b"",
            ("shell", "ip", "-6", "route"): b"",
            ("shell", "ls", driver._CACHE): driver._CACHE.encode() + b"\n",
            (
                "shell",
                "dumpsys",
                "package",
                driver._PACKAGE,
            ): f"  Package [{driver._PACKAGE}] (001):\n    versionName=1.1.5\n".encode(),
        }
        self.ports = {}
        self.now = 0
        self.calls = []
        self.log = OLD
        self.home = dump("tvName", "离线 &amp; 样片")
        self.detail = dump("tvPlay", bounds="[200,4][210,22]")
        self.taps = []
        self.start_events = ["config", "home", "batch"]
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(driver, "monotonic", lambda: self.now))
        stack.enter_context(patch.object(driver, "sleep", lambda t: setattr(self, "now", self.now + t)))
        stack.enter_context(patch.dict(os.environ, ANDROID_SERIAL="phone", ADB_SERVER_SOCKET="bad"))
        self.adb = stack.enter_context(patch.object(driver.subprocess, "run", side_effect=self.fake_adb))

    def fake_adb(self, command, **kwargs):
        self.assertEqual(command[:3], ["adb", "-s", SERIAL])
        self.assertNotIn("ANDROID_SERIAL", kwargs["env"])
        self.assertNotIn("ADB_SERVER_SOCKET", kwargs["env"])
        self.assertLessEqual(kwargs["timeout"], 20)
        self.assertNotIn(self.bundle.title, " ".join(command))
        args = tuple(command[3:])
        self.calls.append(args)
        out = b""
        if args in self.props:
            out = self.props[args]
        elif args == ("reverse", "--list"):
            out = "".join(f"host-8 {k} {v}\n" for k, v in self.ports.items()).encode()
        elif args[:2] == ("reverse", "--no-rebind"):
            self.assertNotIn(args[2], self.ports)
            self.ports[args[2]] = args[3]
        elif args[:2] == ("reverse", "--remove"):
            self.ports.pop(args[2])
        elif args == ("exec-out", "cat", driver._LOG):
            out = b"".join(json.dumps(row).encode() + b"\n" for row in self.log)
        elif args == ("shell", "am", "force-stop", driver._PACKAGE):
            pass
        elif args[:3] == ("shell", "am", "start"):
            self.assertIn(driver._HOME, args)
            for port in driver._PORTS:
                self.assertEqual(self.ports[port], driver._TARGET)
            self.bundle.events.extend(dict(stage=stage) for stage in self.start_events)
        elif args == ("exec-out", "sh", "-c", driver._DUMP):
            out = self.detail if self.taps else self.home
        elif args[:3] == ("shell", "input", "tap"):
            self.taps.append(args[3:])
            if len(self.taps) == 2:
                self.bundle.events.append(dict(stage="segment"))
                self.log = OLD + NEW
        else:
            self.fail("unexpected adb operation")
        return SimpleNamespace(returncode=0, stdout=out)

    def test_new_process_only_and_cleanup(self):
        self.assertEqual(driver.run(self.bundle, SERIAL), NEW)
        self.assertEqual(self.taps, [("26", "34"), ("205", "13")])
        self.assertFalse(self.ports)
        self.server.server_close.assert_called_once()
        self.server.shutdown.assert_called_once()
        for path, host, expected in [
            ("/config.json", "127.0.0.1:18685", True),
            ("/config.json", "127.0.0.1:18710", False),
            ("/part.ts", "127.0.0.1:18710", True),
            ("/part.ts", "localhost:18685", False),
        ]:
            h = self.server.RequestHandlerClass()
            h.path, h.headers, h.send_error = path, {"Host": host}, Mock()
            h.do_GET()
            self.assertEqual(getattr(h, "allowed", False), expected)
            if not expected:
                h.send_error.assert_called_once_with(403)

    def test_replay_window_covers_late_startup(self):
        for seconds in (0, 16, 121, True, 2.5):
            with self.assertRaisesRegex(ValueError, "INVALID_OBSERVATION_WINDOW"):
                driver.run(self.bundle, SERIAL, observation_seconds=seconds)
        self.adb.assert_not_called()
        before = self.now
        self.assertEqual(driver.run(self.bundle, SERIAL, observation_seconds=60), NEW)
        self.assertGreaterEqual(self.now - before, 60)

    def test_refuses_unsafe_targets_before_adb(self):
        for value in (None, "5558", "emulator-12345", "emulator-5558\n", "emulator-１２３４"):
            with self.assertRaisesRegex(ValueError, "EMULATOR_REQUIRED"):
                driver.run(self.bundle, value)
        self.bundle.fetchers[0].online = True
        with self.assertRaisesRegex(ValueError, "OFFLINE_BUNDLE_REQUIRED"):
            driver.run(self.bundle, SERIAL)
        self.adb.assert_not_called()

    def test_refuses_wrong_device_or_config_before_any_mutation(self):
        for key, output in list(self.props.items()):
            self.props[key] = b"invalid"
            with self.subTest(key=key), self.assertRaises(ValueError):
                driver.run(self.bundle, SERIAL)
            self.props[key] = output
        self.assertTrue(all(args in self.props for args in self.calls))
        self.bundle.server.assert_not_called()

    def test_preserves_preexisting_reverse_mapping_even_on_timeout(self):
        self.ports = {"tcp:18685": driver._TARGET}
        self.bundle.events = [{"stage": "config"}]
        self.start_events = ["home"]
        with self.assertRaisesRegex(TimeoutError, "WAIT_CONFIG"):
            driver.run(self.bundle, SERIAL)
        self.assertEqual(self.ports, {"tcp:18685": driver._TARGET})
        self.assertEqual(self.taps, [])
        self.server.shutdown.assert_called_once()
        self.server.server_close.assert_called_once()

    def test_does_not_replace_conflicting_mapping(self):
        self.ports = {"tcp:18710": "tcp:9999"}
        with self.assertRaisesRegex(ValueError, "REVERSE_PORT_BUSY"):
            driver.run(self.bundle, SERIAL)
        self.assertEqual(self.ports, {"tcp:18710": "tcp:9999"})
        self.bundle.server.assert_not_called()

    def test_no_random_taps(self):
        self.home = dump("tvName", "离线 &amp; 样片", copies=2)
        with self.assertRaisesRegex(ValueError, "AMBIGUOUS_UI_TARGET"):
            driver.run(self.bundle, SERIAL)
        self.assertFalse(self.ports)
        self.assertFalse(self.taps)
        self.home = dump("tvName", "离线 &amp; 样片加长版")
        with self.assertRaisesRegex(TimeoutError, "TITLE_NOT_FOUND"):
            driver.run(self.bundle, SERIAL)
        self.assertFalse(self.taps)
        self.assertFalse(self.ports)

    def test_rejects_mixed_and_stale_sessions(self):
        for log in (
            [],
            OLD,
            [dict(SESSION, api=24)],
            [dict(SESSION, app="other")],
            NEW + [dict(type="first_frame", run="old")],
        ):
            with self.assertRaises(ValueError):
                driver._session(log, {"old"})

    def test_no_diagnostics_in_errors(self):
        self.adb.side_effect = TimeoutExpired("adb", 10, output=self.bundle.title.encode())
        with self.assertRaisesRegex(TimeoutError, "^ADB_TIMEOUT$"):
            driver.run(self.bundle, SERIAL)
