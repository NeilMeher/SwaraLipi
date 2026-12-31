# Demonstrate a real transcription workflow

Use the original `clean.wav` in the built studio's `demos` folder. This is a redistributable synthetic signal. Keep about three minutes for playback, interpretation and correction. Avoid sharing private recordings in the public demo.

1. Start the local workstation or launch the Windows application. Use **Import WAV** and choose `clean.wav`. Choose **Siddhi · experimental** and click **Analyze view**. Show the actual worker status.
2. Click the pitch plot to inspect candidates. Switch from Hz to cents. Enter Sa at 196 Hz and confirm it. This is a deliberate demo anchor, not an automatic tonic result. Show the new sample-linked note interpretation and any unresolved regions.
3. Explain the Raga section. With no verified attribution it says unknown. If demonstrating **Add clue**, use an explicitly synthetic test vocabulary and a short compatible phrase. Show that the original pitch trace remains available.
4. Select a score event, play from its original onset, change its Swara and undo or redo. Optionally lock the verified event. Open the Projects list, reopen the saved revision and verify the edit.
5. Export structured JSON and event CSV. Point out that JSON retains continuous pitch and evidence alternatives. CSV is a convenient event projection.

The browser-only alternative is the [live studio](https://swaralipi-punters-projects-20d6c57c.vercel.app/studio.html). It offers real playback, editing and export of supplied synthetic evidence. Live inference runs on the local computer. Record the local workflow above if showing analysis in an application video. `workstation/vii/local_workflow.mjs` is the repeatable Chromium workflow and can capture storyboard frames when `SWARALIPI_DEMO_FRAMES` names an output directory. Use `SWARALIPI_WORKFLOW_PROVIDER=siddhi` for the second local analysis.
