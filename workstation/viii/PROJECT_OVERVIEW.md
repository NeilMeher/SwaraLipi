# SwaraLipi

**A workstation for inspecting and correcting Hindustani classical music transcription.**

In many Hindustani recordings, a singer or instrument performs over a tanpura drone. Both can produce overlapping harmonics. A transcription system has to decide whose pitch it measures, where Sa lies, and which changes belong to a continuous gesture. Losing the recording context makes these errors harder for a musician to correct.

SwaraLipi relates each estimate and edited musical event to the original recording samples. A user can inspect a pitch contour, confirm Sa and register, adjust the score, play the original interval, and export notation or the underlying evidence. Local analysis runs in a Windows workstation. The public browser demo makes supplied synthetic examples editable and playable.

The Siddhi experiment asks whether removing evidence explained by persistent accompaniment and allowing the estimator to abstain can improve pitch selection. It fits a recurring spectral shape, scores residual harmonics and periodicity, and tracks competing pitch candidates. The product keeps the source recording and observations intact while corrections create a separate revision.

On 44 frozen synthetic verification clips, Siddhi recovered **70.5%** of target-present frames within 50 cents versus **30.4%** for the previous automatic research mode. It made five false selections over 2,910 target-absent frames. A cached neural comparator recovered more target pitches with more false selections. Siddhi rarely selected a pitch on the four authentic test windows, and those windows lacked independent pitch labels. This is an assisted research release with an opt-in automatic method.

Neil Meher conceived and directed the project. Research, implementation, testing and drafting were substantially AI-assisted. The project credits the prior work behind its pitch, tonic and music-analysis techniques and records the exact conditions of its experiments.

[Try the interactive studio](https://swaralipi-punters-projects-20d6c57c.vercel.app/studio.html) · [Public source](https://github.com/NeilMeher/SwaraLipi) · [Research report](RESEARCH_REPORT.md) · [Demonstration](DEMONSTRATION.md)
