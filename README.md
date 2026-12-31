# SwaraLipi

SwaraLipi is a source-linked research transcription workstation for Hindustani classical music. It aligns waveform, acoustic pitch candidates, and editable Swara notation to the original recording. Use it to confirm Sa, inspect microtonal movement, align rhythm manually, listen to selected spans, and export analysis.

[Open the live SwaraLipi website](https://swaralipi-punters-projects-20d6c57c.vercel.app/).

![Synthetic demonstration in the SwaraLipi workstation](workstation/reports/studio-browser.png)

## Install and run

Use Python 3.12, including Tk if using the native development application.

```text
python -m venv .venv
python -m pip install -r requirements.txt
python workstation/build_web.py
python workstation/run.py
```

Activate the new virtual environment before installing dependencies. Open the local address printed by the runner. Import a PCM or IEEE float WAV, select a range of at most 15 seconds, analyze the view, and confirm Sa. Use **Set Sa drift** to confirm two tuning anchors on the original recording clock. Analyses and revisions save locally.

On Windows with the WebView2 Runtime, install `python -m pip install pywebview==6.1` and run `python workstation/desktop.py` to open the shared studio in a native window. `python workstation/native_studio.py` opens the Tk development application. Both use the same local project format. These are source-run applications.

## Browser demonstration

Generate a static site with `python workstation/build_web.py --public --output workstation/dist`. Serve the output directory with a static HTTP server. Its examples are original synthetic signals. The website does not upload recordings or run the Python worker.

## Verify

Run `python -m unittest discover -s workstation/tests -v` after building the static assets. Optional repeatable Chromium smoke tests require Node.js and an installed Chromium-based browser. The workflow in `.github/workflows/verify.yml` exercises the clean source layout.

## Scientific scope

Target-source identification remains experimental. The optional source-aware analysis mode derives a stationary source hypothesis from the recording and can abstain while retaining competing pitch trajectories. A frozen 27-clip synthetic run obtained zero false selections across 1,386 target-absent frames at the cost of leaving most target-present frames unresolved. No authentic pitch accuracy has been established. Taal alignment is manual, Raga vocabulary clues are user supplied, and Bhatkhande and Paluskar are notation previews. Carnatic grammar, whole-recording analysis, and desktop installers remain open.

Contributions should include a focused test and preserve the original recording clock, explicit uncertainty, and immutable evidence. Apache License 2.0 applies to the original source and synthetic examples. See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
