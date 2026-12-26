"""Mini App routing, permissions, activation, and nginx transaction tests."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import configure_mini_nginx as nginx
from messenger import mini_launch as mini
from messenger.max.client import MaxApiClient


EXISTING = """# a commented server { listen 443 ssl; server_name bot.example.org; }
server { listen 80; server_name bot.example.org; return 301 https://$host$request_uri; }
server {
    listen [::]:443 ssl http2;
    server_name other.example.org bot.example.org;
    location /webhooks/ { proxy_pass http://127.0.0.1:8081; }
    location /report { add_header X-Report "{#}"; }
}
server { listen 443 ssl; server_name unrelated.org; }
"""


class MiniDeployTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stack.enter_context(patch.object(nginx, "ROOT", self.root))
        self.stack.enter_context(patch.object(nginx, "CERTS", self.root/"certs"))
        self.stack.enter_context(patch.object(mini, "STATE", self.root/"cache"/"receipt"))
        self.stack.enter_context(patch.dict(os.environ, dict(
            MESSENGER_RUNTIME_ENABLED="1", MAX_ENABLED="1", TELEGRAM_ENABLED="1", TELEGRAM_BOT_TOKEN="fake-tg",
            MAX_BOT_TOKEN="fake-max", MAX_WEBHOOK_URL="https://bot.example.org/webhooks/max",
            MAX_WEBHOOK_SECRET="fake-secret", MESSENGER_RUNTIME_HOST="127.0.0.1", MESSENGER_RUNTIME_PORT="8989",
            APPROACH_MINI_MODE="auto", APPROACH_MINI_URL="", MAX_MINI_BOT_USERNAME="", VK_CALLBACK_URL="")))
        self.site = self.root/"bot"
        self.site.write_text(EXISTING)
        self.link = self.root/"enabled"
        self.link.symlink_to(self.site)
        self.dump = f"# configuration file {self.link}:\n{EXISTING}"

    def test_legacy_env_discovers_both_buttons_only_after_verification(self):
        self.assertIsNone(mini.launch_config("telegram"))
        plan = mini.plan()
        self.assertEqual(plan['base'], "https://bot.example.org/mini/approach")
        self.assertEqual(plan['hooks'], ["/webhooks/max"])
        self.assertNotIn("fake", json.dumps(plan))
        with patch.object(MaxApiClient, "get_bot_info", return_value={"username":"@MyBot"}) as me:
            mini.publish(True)
            me.assert_called_once()
        self.assertEqual(mini.launch_config("max"), "MyBot")
        with patch.dict(os.environ, MESSENGER_RUNTIME_ENABLED="0"):
            self.assertIsNone(mini.launch_config("telegram"))
        self.assertEqual(mini.launch_config("telegram"), plan["base"]+"/telegram")
        self.assertNotIn("fake", mini.STATE.read_text())
        os.environ["MAX_WEBHOOK_URL"] = "https://new.example.org/webhooks/max"
        self.assertIsNone(mini.launch_config("max"))
        mini.publish(False)
        self.assertIsNone(mini.launch_config("telegram"))

    def test_max_lookup_failure_does_not_remove_telegram(self):
        with patch.object(MaxApiClient,"get_bot_info",side_effect=ValueError("offline")):
            mini.publish(True)
        self.assertIsNone(mini.launch_config("max"))
        self.assertIsNotNone(mini.launch_config("telegram"))
        os.environ["MAX_MINI_BOT_USERNAME"] = "KnownBot"
        with patch.object(MaxApiClient, "get_bot_info") as me:
            mini.publish(True)
            me.assert_not_called()
        self.assertEqual(mini.launch_config("max"), "KnownBot")

    def test_disabled_or_no_host(self):
        os.environ["APPROACH_MINI_MODE"] = "off"
        self.assertEqual(mini.plan(), {"mode":"off"})
        os.environ.update(APPROACH_MINI_MODE="auto", MAX_WEBHOOK_URL="", MAX_ENABLED="0")
        self.assertEqual(mini.plan(), {"mode":"unconfigured"})
        os.environ["APPROACH_MINI_URL"] = "https://tg.example.com"
        self.assertEqual(mini.plan()["platforms"], ["telegram"])
        self.assertEqual(mini.plan()["base"], "https://tg.example.com/mini/approach")
        os.environ["APPROACH_MINI_URL"] = "https://user:pwd@tg.example.com"
        with self.assertRaises(ValueError):
            mini.plan()

    def candidate(self, port=8989):
        return nginx.candidate("bot.example.org", f"127.0.0.1:{port}", ["/webhooks/max"], self.dump)

    def test_precise_selection_symlink_and_idempotence(self):
        path, edited = self.candidate()
        self.assertEqual(path, self.site)
        self.assertIn("proxy_pass http://127.0.0.1:8989;", edited)
        self.assertIn("location /webhooks/ { proxy_pass http://127.0.0.1:8081; }", edited)
        self.assertTrue(edited.endswith("server { listen 443 ssl; server_name unrelated.org; }\n"))
        self.assertEqual(edited.count(nginx.START), 1)
        with patch.object(nginx, "run") as run, patch.object(nginx.time, "sleep"):
            nginx.apply(path, edited, lambda: True)
            self.assertEqual(run.call_count, 2)
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(next((self.root/"gfs-backups").iterdir()).read_text(), EXISTING)
        self.assertEqual(self.candidate()[1], edited)
        self.assertEqual(self.candidate(9001)[1], edited.replace(":8989", ":9001"))
        self.site.write_text(edited.replace("access_log off", "access_log /var/log/custom"))
        with self.assertRaises(nginx.SetupError):
            self.candidate()

    def test_never_replaces_ambiguous_or_manual_sites(self):
        for config in (EXISTING*2, EXISTING.replace("/report", "/mini/approach/"), "server { listen 80; }"):
            self.site.write_text(config)
            with self.assertRaises(nginx.SetupError):
                self.candidate()
            self.assertEqual(self.site.read_text(), config)

    def test_rollback_for_bad_syntax_reload_and_https(self):
        for fail in ("syntax", "reload", "probe"):
            path, edited = self.candidate()
            seen = []
            def cli(*args):
                seen.append(args)
                if len(seen) == {"syntax":1,"reload":2,"probe":-1}[fail]:
                    raise nginx.SetupError("failed")
            with patch.object(nginx, "run", cli), patch.object(nginx.time, "sleep"):
                with self.assertRaises(nginx.SetupError):
                    nginx.apply(path, edited, lambda: False)
            self.assertEqual(path.read_text(), EXISTING)
            self.assertEqual(seen[-1], ("nginx", "-t") if fail=="syntax" else ("systemctl","reload","nginx"))

    def test_fresh_host_needs_certificate_and_preserves_webhook(self):
        self.site.unlink()
        (self.root/"conf.d").mkdir()
        live = nginx.CERTS/"bot.example.org"
        live.mkdir(parents=True)
        for filename in ("fullchain.pem", "privkey.pem"):
            (live/filename).touch()
        path, content = self.candidate()
        self.assertIn("location = /webhooks/max", content)
        self.assertNotIn("/webhooks/vk", content)
        self.assertIn("location / { return 404; }", content)
        with patch.object(nginx, "run"), patch.object(nginx.time,"sleep"):
            with self.assertRaises(nginx.SetupError):
                nginx.apply(path, content, lambda: False)
        self.assertFalse(path.exists())
        path.write_text(content)
        self.dump = f"# configuration file {path}:\n{content}"
        self.assertEqual(self.candidate(9001)[1], content.replace(":8989", ":9001"))

    def test_external_proxy_or_wrong_host_never_written(self):
        with patch.object(nginx, "run") as run, patch.object(nginx, "probe", return_value={"max":"ok"}) as probe:
            nginx.configure(mini.plan())
            run.assert_not_called()
            probe.side_effect = [{"max":"a"},{"max":"b"}]
            with self.assertRaises(nginx.SetupError):
                nginx.configure({**mini.plan(), "mode":"external"})
            for field, bad in [("base", "https://bad;location/mini/approach"),("host", "8.8.8.8"),
                               ("port", 65536), ("platforms", ["other"]), ("hooks", ["/admin"])]:
                with self.assertRaises(nginx.SetupError):
                    nginx.configure({**mini.plan(), field:bad})
            run.assert_not_called()


class MiniHelperTests(unittest.TestCase):
    def test_real_plan_receipt_and_optional_and_strict_failures(self):
        import subprocess
        import sys
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base/"messenger").symlink_to(root/"messenger", target_is_directory=True)
            (base/".venv/bin").mkdir(parents=True)
            (base/".venv/bin/python").symlink_to(sys.executable)
            stub = base/"runuser"
            stub.write_text('#!/bin/bash\nshift 3\nexec "$@"\n')
            stub.chmod(0o755)
            (base/"deploy_mini_app.sh").write_bytes((root/"deploy_mini_app.sh").read_bytes())
            (base/"configure_mini_nginx.py").write_text(
                "import sys,json,os\n"
                "cfg=json.loads(sys.argv[1])\n"
                "assert cfg['platforms']==['telegram','max'] and 'token-test' not in sys.argv[1]\n"
                "sys.exit(int(os.environ['PROBE']))\n")
            envfile = base/".env"
            settings = ("TELEGRAM_ENABLED=1\nTELEGRAM_BOT_TOKEN=token-test\nMAX_ENABLED=1\n"
                        "MAX_MINI_BOT_USERNAME=TestBot\nMAX_WEBHOOK_SECRET=secret-test\n"
                        "MAX_WEBHOOK_URL=https://bot.example.org/webhooks/max\nMAX_BOT_TOKEN=token-test\n")
            for mode, code, status in [("auto",0,"telegram,max"),("auto",2,"pending"),
                                        ("off",0,"disabled"),("required",2,"failed")]:
                envfile.write_text(settings+"APPROACH_MINI_MODE="+mode+"\n")
                result = subprocess.run(["bash", str(base/"deploy_mini_app.sh"), str(base), "service"],
                                        env={"PATH":str(base)+":"+os.environ["PATH"], "PROBE":str(code)},
                                        cwd=base, text=True, capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 2 if status=="failed" else 0, result.stderr)
                if status!="failed":
                    self.assertEqual(result.stdout.strip(),status)
                self.assertNotIn("token-test",result.stderr)
                receipt = json.loads((base/".cache_gfs/approach-mini.json").read_text())
                self.assertEqual(receipt["platforms"], ["telegram","max"] if code==0 and mode=="auto" else [])
                self.assertEqual(envfile.read_text(),settings+"APPROACH_MINI_MODE="+mode+"\n")
