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

Activate the new virtual environment before installing dependencies. Open the local address printed by the runner. Import a PCM or IEEE float WAV, select a range of at most 15 seconds, analyze the view, and confirm Sa. Select **Siddhi · experimental** to try the new accompaniment-aware mode. Use **Set Sa drift** to confirm two tuning anchors on the original recording clock. Select a score event to play its original onset, edit it, and export JSON, notation, event CSV, or a printable PDF. Analyses and revisions save locally.

On Windows with the WebView2 Runtime, install `python -m pip install pywebview==6.1` and run `python workstation/desktop.py` to open the shared studio in a native window. `python workstation/native_studio.py` opens the Tk development application. Both use the same local project format. For an owner-local portable build, use the extracted release tree and `python -m pip install pyinstaller==6.22.3`, then run `python workstation/vii/build_windows.py --source . --output <new-build-folder>`. Keep the `_internal` folder with `SwaraLipi.exe`. The bundled WebView requires the installed Windows WebView2 Runtime.

## Browser demonstration

Generate a static site with `python workstation/build_web.py --public --output workstation/dist`. Serve the output directory with a static HTTP server. Its examples are original synthetic signals. The website does not upload recordings or run the Python worker.

## Verify

Run `python -m unittest discover -s workstation/tests -v` after building the static assets. Optional repeatable Chromium smoke tests require Node.js and an installed Chromium-based browser. The workflow in `.github/workflows/verify.yml` exercises the clean source layout.

## Scientific scope

The frozen Siddhi mode recovered 70.5% of target-present frames within 50 cents in 44 generated verification mixtures versus 30.4% for the previous source-aware mode on the same clips. It made five false selections across 2,910 target-absent frames. Four authentic excerpts had limited coverage and lacked independent pitch references. Pulse suggestions are periodic onset estimates. Taal alignment is manual, Raga clues are user supplied, and Bhatkhande and Paluskar are notation previews. [Research report](workstation/viii/RESEARCH_REPORT.md) · [Demonstration](workstation/viii/DEMONSTRATION.md) · [Project overview](workstation/viii/PROJECT_OVERVIEW.md)

Contributions should include a focused test and preserve the original recording clock, explicit uncertainty, and immutable evidence. Apache License 2.0 applies to the original source and synthetic examples. See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
