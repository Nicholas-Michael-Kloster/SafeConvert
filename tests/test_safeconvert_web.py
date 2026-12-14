import hashlib
import json
import os
import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "web"
ANDROID_ASSETS_DIR = REPO_ROOT / "android" / "app" / "src" / "main" / "assets" / "safeconvert"
APPLE_ASSETS_DIR = REPO_ROOT / "apple" / "SafeConvert" / "Resources" / "safeconvert"
ZOE_ANDROID_ASSETS_DIR = Path("/home/cowboy/research/Zoe/mobile/android/app/src/main/assets/safeconvert")
ZOE_SHARED_ASSETS_DIR = Path("/home/cowboy/research/Zoe/mobile/shared/safeconvert")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


@pytest.fixture(scope="module")
def http_server_url():
    handler = partial(QuietHandler, directory=str(WEB_DIR))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/index.html"
    finally:
        server.shutdown()
        server.server_close()


CHROME_PATH = "/usr/bin/google-chrome"


def _launch_browser(p):
    if os.path.exists(CHROME_PATH):
        return p.chromium.launch(executable_path=CHROME_PATH)
    return p.chromium.launch()


def _attach_guards(page, allowed_origin=None):
    console_errors = []
    page_errors = []
    failed_requests = []
    external_requests = []

    def on_console(msg):
        if msg.type == "error":
            console_errors.append(msg.text)

    def on_pageerror(err):
        page_errors.append(str(err))

    def on_request(req):
        url = req.url
        if url.startswith(("data:", "blob:")):
            return
        if allowed_origin:
            if not url.startswith(allowed_origin):
                external_requests.append(url)
        else:
            if not url.startswith("file://"):
                external_requests.append(url)

    def on_request_failed(req):
        failed_requests.append(f"{req.url}: {req.failure}")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("request", on_request)
    page.on("requestfailed", on_request_failed)
    return console_errors, page_errors, failed_requests, external_requests


def test_asset_parity_and_static_hygiene():
    expected_files = ["icon-192.png", "icon-512.png", "index.html", "manifest.json", "sw.js"]
    dirs = [WEB_DIR, ANDROID_ASSETS_DIR, APPLE_ASSETS_DIR]
    for opt_dir in (ZOE_ANDROID_ASSETS_DIR, ZOE_SHARED_ASSETS_DIR):
        if opt_dir.is_dir():
            dirs.append(opt_dir)
    for directory in dirs:
        assert directory.is_dir(), f"Missing directory: {directory}"
        present = sorted(p.name for p in directory.iterdir())
        assert present == expected_files, f"File mismatch in {directory}: {present}"

    for fname in expected_files:
        digests = {
            str(d): hashlib.sha256((d / fname).read_bytes()).hexdigest()
            for d in dirs
        }
        assert len(set(digests.values())) == 1, f"Parity mismatch for {fname}: {digests}"

    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    sw_js = (WEB_DIR / "sw.js").read_text(encoding="utf-8")
    manifest_json = (WEB_DIR / "manifest.json").read_text(encoding="utf-8")

    for name, content in [("index.html", index_html), ("sw.js", sw_js), ("manifest.json", manifest_json)]:
        assert "\u2014" not in content, f"Forbidden em dash U+2014 found in {name}"

    assert 'http-equiv="Content-Security-Policy"' in index_html
    assert "connect-src 'none'" in index_html
    assert not re.search(r"<script[^>]+src=", index_html, re.IGNORECASE)
    assert not re.search(r"<link[^>]+href=[\"']https?://", index_html, re.IGNORECASE)
    assert "safeconvert-v2" in sw_js
    assert "status: 403" in sw_js
    manifest = json.loads(manifest_json)
    assert manifest.get("scope") == "./"


def test_all_eight_categories_copy_and_911_unlock(http_server_url):
    origin = http_server_url.rsplit("/", 1)[0]
    with sync_playwright() as p:
        browser = _launch_browser(p)
        context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
        page = context.new_page()
        console_errors, page_errors, failed_requests, external_requests = _attach_guards(page, origin)

        page.goto(http_server_url, wait_until="load")
        assert page.locator("#help").is_hidden()

        # Normal decimals never false-trigger
        for safe_val in ("0", "0.00", "112", "0.5"):
            page.fill("#value", safe_val)
            assert page.locator("#help").is_hidden()

        # Length
        page.click(".cat-tab:has-text('Length')")
        page.select_option("#from", "Inches")
        page.select_option("#to", "Centimeters")
        page.fill("#value", "100")
        assert page.locator("#result").inner_text() == "254"
        page.select_option("#from", "Millimeters")
        page.select_option("#to", "Meters")
        page.fill("#value", "1000")
        assert page.locator("#result").inner_text() == "1"
        page.select_option("#from", "Nautical Miles")
        page.select_option("#to", "Meters")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "1852"

        # Weight
        page.click(".cat-tab:has-text('Weight')")
        page.select_option("#from", "Pounds")
        page.select_option("#to", "Ounces")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "16"
        page.select_option("#from", "Milligrams")
        page.select_option("#to", "Grams")
        page.fill("#value", "1000")
        assert page.locator("#result").inner_text() == "1"
        page.select_option("#from", "Metric Tons")
        page.select_option("#to", "Kilograms")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "1000"

        # Temperature including Kelvin & <= 0 K clamping/note
        page.click(".cat-tab:has-text('Temperature')")
        page.fill("#value", "212")
        assert page.locator("#result").inner_text() == "100"
        page.click("#swap")
        page.fill("#value", "0")
        assert page.locator("#result").inner_text() == "32"
        page.select_option("#from", "Kelvin")
        page.select_option("#to", "Celsius")
        page.fill("#value", "0")
        assert page.locator("#result").inner_text() == "-273.15"
        assert "Absolute zero" in page.locator("#resultNote").inner_text()
        page.fill("#value", "-25")
        assert page.locator("#result").inner_text() == "-273.15"
        assert "Clamped to absolute zero" in page.locator("#resultNote").inner_text()

        # Volume
        page.click(".cat-tab:has-text('Volume')")
        page.select_option("#from", "Gallons")
        page.select_option("#to", "Cups")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "16"
        page.select_option("#from", "Cups")
        page.select_option("#to", "Fluid Ounces")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "8"
        page.select_option("#from", "Tablespoons")
        page.select_option("#to", "Teaspoons")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "3"
        page.select_option("#from", "Cups")
        page.select_option("#to", "Milliliters")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "236.59"

        # Speed
        page.click(".cat-tab:has-text('Speed')")
        page.select_option("#from", "km/h")
        page.select_option("#to", "m/s")
        page.fill("#value", "36")
        assert page.locator("#result").inner_text() == "10"

        # Area
        page.click(".cat-tab:has-text('Area')")
        page.select_option("#from", "hectares")
        page.select_option("#to", "sq m")
        page.fill("#value", "1")
        assert page.locator("#result").inner_text() == "10000"

        # Data (SI vs Binary)
        page.click(".cat-tab:has-text('Data')")
        page.select_option("#from", "Bytes")
        page.select_option("#to", "KiB (Binary 1024)")
        page.fill("#value", "1024")
        assert page.locator("#result").inner_text() == "1"
        page.select_option("#to", "KB (SI 1000)")
        page.fill("#value", "1000")
        assert page.locator("#result").inner_text() == "1"

        # Time & Copy Result button
        page.click(".cat-tab:has-text('Time')")
        page.select_option("#from", "Hours")
        page.select_option("#to", "Minutes")
        page.fill("#value", "2")
        assert page.locator("#result").inner_text() == "120"
        assert page.locator("#copyResultBtn").is_visible()
        page.click("#copyResultBtn")
        page.wait_for_function("() => document.querySelector('#copyResultBtn').innerText.includes('Copied')")
        copied = page.evaluate("() => navigator.clipboard.readText()")
        assert copied == "120 Minutes"

        # 911 code triggers help even on non-Length category and decimals
        page.fill("#value", "9.11")
        assert page.locator("#help").is_visible()
        assert page.input_value("#value") == ""

        page.click("#exit")
        assert page.locator("#help").is_hidden()
        assert page.locator("#converter").is_visible()

        assert console_errors == []
        assert page_errors == []
        assert failed_requests == []
        assert external_requests == []
        browser.close()


def test_webcrypto_vault_hashing_export_and_file_stamp(http_server_url, tmp_path):
    origin = http_server_url.rsplit("/", 1)[0]
    with sync_playwright() as p:
        browser = _launch_browser(p)
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()
        console_errors, page_errors, failed_requests, external_requests = _attach_guards(page, origin)

        page.goto(http_server_url, wait_until="load")
        page.fill("#value", "911")
        assert page.locator("#help").is_visible()
        page.click("#zoeToggle")
        assert page.locator("#zoeBody").is_visible()

        # Save text note and verify SHA-256 matches Python hashlib
        note_text = "Observed vehicle plate ABC-1234 outside gate"
        page.fill("#logInput", note_text)
        page.click("#logSaveBtn")
        page.wait_for_function(
            "() => document.querySelector('#evidenceList').innerText.includes('Observed vehicle plate')"
        )
        ev_text = page.locator("#evidenceList").inner_text()
        assert "SHA-256:" in ev_text

        stored_entries = page.evaluate("() => JSON.parse(localStorage.getItem('uc_log_v1') || '[]')")
        assert len(stored_entries) == 1
        entry = stored_entries[0]
        expected_note_sha = hashlib.sha256(f"{entry['timestampUtc']}\n{note_text}".encode("utf-8")).hexdigest()
        assert entry["sha256"] == expected_note_sha

        # Local read-only file SHA-256 hash stamp (never uploaded)
        sample_file = tmp_path / "receipt_photo.bin"
        sample_bytes = b"SafeConvert local evidence bytes \x00\x01\x02\xff"
        sample_file.write_bytes(sample_bytes)
        expected_file_sha = hashlib.sha256(sample_bytes).hexdigest()

        page.set_input_files("#fileHashInput", str(sample_file))
        page.wait_for_function(
            f"() => document.querySelector('#fileHashResult').innerText.includes('{expected_file_sha}')"
        )
        assert page.locator("#fileHashSaveBtn").is_visible()
        page.click("#fileHashSaveBtn")
        page.wait_for_function(
            "() => document.querySelectorAll('#evidenceList .ev-card').length === 2"
        )

        # Client-side JSON Blob export
        with page.expect_download() as dl_info:
            page.click("#downloadLogBtn")
        dl = dl_info.value
        assert dl.suggested_filename.startswith("safeconvert-safety-log-")
        dl_path = tmp_path / dl.suggested_filename
        dl.save_as(str(dl_path))
        receipt = json.loads(dl_path.read_text(encoding="utf-8"))
        assert receipt["app"] == "SafeConvert"
        assert receipt["entryCount"] == 2
        assert len(receipt["manifestSha256"]) == 64

        # Set WebCrypto passcode -> encrypts uc_vault_v2 and removes plaintext uc_log_v1
        page.click("#vaultPassToggle")
        page.fill("#vaultPassInput", "7429")
        page.click("#vaultPassSaveBtn")
        page.wait_for_function("() => !!localStorage.getItem('uc_vault_v2')")
        assert page.evaluate("() => localStorage.getItem('uc_log_v1')") is None
        vault_obj = page.evaluate("() => JSON.parse(localStorage.getItem('uc_vault_v2'))")
        assert vault_obj["v"] == 2
        assert vault_obj["kdf"] == "PBKDF2-SHA256"
        assert vault_obj["iter"] == 200000

        # Exit auto-locks vault
        page.click("#exit")
        assert page.locator("#help").is_hidden()

        # Re-open 911 -> vault is locked
        page.fill("#value", "911")
        page.click("#zoeToggle")
        assert page.locator("#vaultLockGate").is_visible()
        assert page.locator("#evidenceList").is_hidden()

        # Wrong passcode stays locked
        page.fill("#vaultUnlockInput", "0000")
        page.click("#vaultUnlockBtn")
        page.wait_for_function(
            "() => document.querySelector('#vaultLockError').innerText.includes('Incorrect passcode')"
        )
        assert page.locator("#vaultLockGate").is_visible()

        # Correct passcode unlocks
        page.fill("#vaultUnlockInput", "7429")
        page.click("#vaultUnlockBtn")
        page.wait_for_function("() => document.querySelector('#vaultLockGate').classList.contains('hidden')")
        assert page.locator("#evidenceList").is_visible()
        assert "Observed vehicle plate ABC-1234 outside gate" in page.locator("#evidenceList").inner_text()

        # Lock now button works
        page.click("#vaultLockNowBtn")
        assert page.locator("#vaultLockGate").is_visible()
        assert page.locator("#evidenceList").is_hidden()

        # Unlock, then verify visibilitychange ('hidden') auto-locks vault
        page.fill("#vaultUnlockInput", "7429")
        page.click("#vaultUnlockBtn")
        page.wait_for_function("() => document.querySelector('#vaultLockGate').classList.contains('hidden')")
        page.evaluate("""() => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        assert page.locator("#vaultLockGate").is_visible()
        assert page.locator("#evidenceList").is_hidden()

        # Unlock again and remove passcode
        page.fill("#vaultUnlockInput", "7429")
        page.click("#vaultUnlockBtn")
        page.wait_for_function("() => document.querySelector('#vaultLockGate').classList.contains('hidden')")
        page.click("#vaultPassToggle")
        page.fill("#vaultPassInput", "7429")
        page.click("#vaultPassSaveBtn")
        page.wait_for_function("() => !localStorage.getItem('uc_vault_v2')")

        # Wipe log clean
        page.click("#wipeLogAsk")
        page.click("#wipeLogYes")
        assert page.locator("#evidenceList .ev-card").count() == 0

        assert console_errors == []
        assert page_errors == []
        assert failed_requests == []
        assert external_requests == []
        browser.close()


def test_non_secure_without_crypto_subtle_fallback(http_server_url):
    origin = http_server_url.rsplit("/", 1)[0]
    with sync_playwright() as p:
        browser = _launch_browser(p)
        context = browser.new_context()
        page = context.new_page()
        console_errors, page_errors, failed_requests, external_requests = _attach_guards(page, origin)

        # Simulate restricted / non-secure context where window.crypto.subtle is unavailable
        page.add_init_script(
            "Object.defineProperty(window.crypto, 'subtle', { configurable: true, get: () => undefined });"
        )
        page.goto(http_server_url, wait_until="load")
        page.fill("#value", "911")
        assert page.locator("#help").is_visible()
        page.click("#zoeToggle")

        # Non-blocking notice displayed, passcode buttons hidden, no TypeError
        assert page.locator("#webCryptoNotice").is_visible()
        assert page.locator("#vaultPassSection").is_hidden()

        # Pure-JS SHA-256 note saving still works cleanly
        note = "Fallback hash check without crypto.subtle"
        page.fill("#logInput", note)
        page.click("#logSaveBtn")
        page.wait_for_function(
            "() => document.querySelector('#evidenceList').innerText.includes('Fallback hash check')"
        )
        stored = page.evaluate("() => JSON.parse(localStorage.getItem('uc_log_v1') || '[]')")
        assert len(stored) == 1
        expected_sha = hashlib.sha256(f"{stored[0]['timestampUtc']}\n{note}".encode("utf-8")).hexdigest()
        assert stored[0]["sha256"] == expected_sha

        assert console_errors == []
        assert page_errors == []
        assert failed_requests == []
        assert external_requests == []
        browser.close()


def test_file_protocol_loads_and_converts_offline():
    file_url = (WEB_DIR / "index.html").as_uri()
    with sync_playwright() as p:
        browser = _launch_browser(p)
        page = browser.new_page()
        console_errors, page_errors, failed_requests, external_requests = _attach_guards(page, None)

        page.goto(file_url, wait_until="load")
        page.fill("#value", "12")
        page.select_option("#from", "Inches")
        page.select_option("#to", "Feet")
        assert page.locator("#result").inner_text() == "1"

        page.fill("#value", "911")
        assert page.locator("#help").is_visible()
        page.click("#zoeToggle")
        page.fill("#logInput", "Offline file:// verification")
        page.click("#logSaveBtn")
        assert "SHA-256:" in page.locator("#evidenceList").inner_text()

        assert console_errors == []
        assert page_errors == []
        assert failed_requests == []
        assert external_requests == []
        browser.close()


def test_csp_connect_none_sw_and_mobile_layout(http_server_url):
    origin = http_server_url.rsplit("/", 1)[0]
    with sync_playwright() as p:
        browser = _launch_browser(p)
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()
        page_errors = []
        external_requests = []
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("request", lambda r: None if r.url.startswith((origin, "data:", "blob:")) else external_requests.append(r.url))

        page.goto(http_server_url, wait_until="load")

        # Verify mobile viewport has zero horizontal overflow on converter cover
        overflow_cover = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
        assert overflow_cover is False

        # Verify CSP connect-src 'none' blocks outbound fetch() with zero network egress
        blocked = page.evaluate("""async () => {
            try {
                await fetch('https://example.com/');
                return false;
            } catch (e) {
                return true;
            }
        }""")
        assert blocked is True
        assert external_requests == []

        # Verify Service Worker registration uses sw.js -> safeconvert-v2
        sw_ready = page.evaluate("""async () => {
            if (!('serviceWorker' in navigator)) return false;
            const reg = await navigator.serviceWorker.ready;
            const keys = await caches.keys();
            return !!(reg && keys.includes('safeconvert-v2'));
        }""")
        assert sw_ready is True

        # Verify mobile layout inside help layer too
        page.fill("#value", "911")
        assert page.locator("#help").is_visible()
        overflow_help = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
        assert overflow_help is False

        assert page_errors == []
        browser.close()

