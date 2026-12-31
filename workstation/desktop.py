"""Launch the shared SwaraLipi studio in a native Windows WebView2 window."""
import argparse
import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic, sleep

from run import ROOT, make_server


def launch(data, static, smoke=False):
    if sys.platform != "win32":
        raise RuntimeError("This native shell requires Windows and the WebView2 Runtime.")
    try:
        import webview
    except ImportError as error:
        raise RuntimeError("Install the optional pywebview 6.1 dependency in the workstation environment.") from error

    with make_server(0, data, static) as server:
        serving = Thread(target=server.serve_forever, daemon=True)
        serving.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        result = {}
        loaded = Event()
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True
            window = webview.create_window("SwaraLipi · Transcription Studio", url, width=1320, height=900,
                                           min_size=(550, 550), hidden=smoke)
            window.events.loaded += loaded.set

            def check():
                try:
                    if not loaded.wait(timeout=20):
                        raise TimeoutError("WebView2 did not load the studio")
                    deadline = monotonic() + 15
                    while monotonic() < deadline:
                        if window.evaluate_js("Boolean(document.querySelector('#open-project:not(:disabled)'))"):
                            break
                        sleep(.15)
                    else:
                        raise TimeoutError("The shared studio did not enable its local project workflow")
                    result.update({"renderer":"Edge WebView2", "studio_projects_enabled":True,
                                   "local_origin":window.evaluate_js("location.hostname"),
                                   "title":window.evaluate_js("document.title")})
                    if result["local_origin"] != "127.0.0.1" or "SwaraLipi" not in result["title"]:
                        raise RuntimeError("Native shell loaded an unexpected studio")
                except Exception as error:
                    result["error"] = str(error)
                finally:
                    window.destroy()

            webview.start(check if smoke else None, gui="edgechromium", private_mode=True)
        finally:
            server.shutdown()
            server.supervisor.shutdown()
            serving.join(timeout=2)
    if smoke:
        if not result or "error" in result:
            raise RuntimeError(result.get("error", "WebView2 did not execute the smoke test"))
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "local/projects")
    parser.add_argument("--static", type=Path, default=ROOT / "dist")
    parser.add_argument("--smoke", action="store_true", help="Open and verify a hidden native window")
    args = parser.parse_args()
    try:
        report = launch(args.data, args.static, args.smoke)
    except RuntimeError as error:
        parser.exit(1, str(error) + "\n")
    if report:
        print(json.dumps(report, indent=2))
