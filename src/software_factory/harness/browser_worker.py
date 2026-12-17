"""Executed only in the isolated browser image."""

import base64
import inspect
import json
import runpy
import time
import zipfile
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


def ready(url, seconds):
    class Local(HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    opener = build_opener(Local())
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with opener.open(url, timeout=1) as response:
                if 200 <= response.status < 300:
                    return True
        except OSError:
            pass
        time.sleep(0.2)
    return False


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or 80


def restrict_origin(context, url):
    approved = origin(url)

    context.route(
        "**/*",
        lambda route: (
            route.continue_()
            if origin(route.request.url) == approved
            else route.abort()
        ),
    )
    context.route_web_socket("**/*", lambda ws: ws.close())


def trace(context):
    # Retain timing and action names. Drop request bodies, URLs, arguments and resources.
    context.tracing.stop(path="/tmp/raw.zip")
    with (
        zipfile.ZipFile("/tmp/raw.zip") as source,
        zipfile.ZipFile("/tmp/actions.zip", "w") as target,
    ):
        events = []
        for line in source.read("trace.trace").splitlines():
            row = json.loads(line)
            if row["type"] in ("context-options", "before", "after"):
                events.append(
                    json.dumps(
                        {
                            k: v
                            for k, v in row.items()
                            if k
                            in (
                                "type",
                                "version",
                                "origin",
                                "browserName",
                                "wallTime",
                                "monotonicTime",
                                "callId",
                                "class",
                                "method",
                                "apiName",
                                "startTime",
                                "endTime",
                            )
                        }
                    )
                )
        target.writestr("trace.trace", "\n".join(events))
        target.writestr("trace.network", "")
    return Path("/tmp/actions.zip").read_bytes()


def main():
    config = json.loads(Path("/app/settings.json").read_text())
    url = config["url"]
    if url and not ready(url, config["wait"]):
        return {"error": "Application readiness timeout"}
    if config["probe"] == "http":
        return {"ready": True}
    import io

    from PIL import Image, ImageChops
    from playwright.sync_api import sync_playwright

    with sync_playwright() as engine:
        # Playwright routes only the first request in a redirect chain. Apply
        # the allowlist at Chromium's network layer for every hop and popup.
        args = []
        if url:
            target = urlsplit(url)
            args = [
                "--proxy-server=http://blocked.invalid:80",
                "--host-resolver-rules=MAP blocked.invalid ~NOTFOUND",
                f"--proxy-bypass-list=<-loopback>;{target.scheme}://{target.netloc}",
            ]
        browser = engine.chromium.launch(headless=config["headless"], args=args)
        identity = {
            "chromium": browser.version,
            "playwright": version("playwright"),
            "viewport": config["viewport"],
        }
        if config["probe"]:
            browser.new_page().close()
            return identity
        namespace = runpy.run_path("/app/scenario.py")
        tests = {name: namespace.get(name) for name in config["tests"]}
        if (
            not tests
            or len(tests) > 16
            or any(
                not inspect.isfunction(test)
                or test.__name__ != name
                or inspect.iscoroutinefunction(test)
                for name, test in tests.items()
            )
        ):
            return {"error": "Expected 1–16 test_ functions"}
        approved = Path("/app/approved.png")
        if approved.exists():
            tests["visual"] = None
        files = {}
        outcomes = {}
        signals = []

        def save(name, data):
            files[name] = base64.b64encode(data).decode()

        def signal(kind, status=0):
            if len(signals) < 100:
                signals.append([kind, status])

        for index, (name, test) in enumerate(tests.items()):
            context = browser.new_context(
                viewport=config["viewport"],
                locale="en-US",
                timezone_id="UTC",
                reduced_motion="reduce",
                service_workers="block",
            )
            context.set_default_timeout(config["timeout"])
            restrict_origin(context, url)
            if config["tracing"] != "never":
                context.tracing.start()
            page = context.new_page()
            page.on(
                "console",
                lambda msg: signal("console") if msg.type == "error" else None,
            )
            page.on("pageerror", lambda _: signal("exception"))
            page.on("requestfailed", lambda _: signal("network"))
            page.on(
                "response",
                lambda res: signal("http", res.status) if res.status >= 400 else None,
            )
            prefix = str(index)
            try:
                response = page.goto(url)
                assert response and response.ok and origin(page.url) == origin(url)
                if test:
                    if test(page) is not None:
                        raise ValueError("Expected synchronous assertions")
                else:
                    current = Image.open(
                        io.BytesIO(page.screenshot(animations="disabled"))
                    ).convert("RGB")
                    reference = Image.open(approved).convert("RGB")
                    assert current.size == reference.size
                    diff = ImageChops.difference(current, reference)
                    if diff.getbbox():
                        if config["screenshots"] != "never":
                            buf = io.BytesIO()
                            diff.save(buf, "PNG")
                            save(prefix + "-diff.png", buf.getvalue())
                        raise AssertionError()
                assert origin(page.url) == origin(url)
                outcomes[name] = "passed"
            except Exception as exc:
                outcomes[name] = type(exc).__name__
            failed = outcomes[name] != "passed"
            if (
                config["screenshots"] == "always"
                or failed
                and config["screenshots"] == "on-failure"
            ):
                save(prefix + ".png", page.screenshot(animations="disabled"))
                save(
                    prefix + ".aria",
                    page.locator("body").aria_snapshot().encode()[:64000],
                )
            if (
                config["tracing"] == "always"
                or failed
                and config["tracing"] == "on-failure"
            ):
                save(prefix + ".zip", trace(context))
            context.close()
        browser.close()
        return dict(identity=identity, files=files, outcomes=outcomes, signals=signals)


if __name__ == "__main__":
    print(json.dumps(main()))
