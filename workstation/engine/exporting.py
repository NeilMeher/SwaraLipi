"""Source-linked text and SVG projections of the canonical notation."""
from html import escape
from math import log2
from statistics import median
import struct

STYLES={"bhatkhande","paluskar","roman"}


def notation_text(document,style):
    if style not in STYLES:
        raise ValueError("Unknown notation format")
    rate=document["source"]["sample_rate"]
    header=[f"SwaraLipi · {style.title()} preview",f"Analysis {document['revision']}",
            "Times refer to the original recording. [?] register unresolved.",""]
    for e in document["notation"][style]:
        a,b=e["start"],e["end"]
        q=e["rhythm"]
        labels=[g["label"] or g["kind"] for g in document["gestures"] if g["id"] in e["gestures"]]
        position=(f" | {q['matra']} Matra, duration {q['duration_matra']}" +
                  (" | Sam" if q["sam"] else " | Khali" if q["khali"] else "")) if q else ""
        header.append(f"{a/rate:.3f}–{b/rate:.3f} s [{a},{b}) | {e['glyph']}{position}" +
                      (" | "+", ".join(labels) if labels else ""))
    return "\n".join(header)+"\n"


def notation_svg(document,style):
    lines=notation_text(document,style).splitlines()
    height=52+len(lines)*25
    text="".join(f'<text x="24" y="{35+i*25}" fill="#211b16">{escape(line)}</text>' for i,line in enumerate(lines))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" role="img" width="1000" height="{height}" '
            f'viewBox="0 0 1000 {height}"><title>Source-linked notation</title>'
            '<rect width="100%" height="100%" fill="#fffcf6"/><g font-family="Noto Sans Devanagari, sans-serif" '
            f'font-size="15">{text}</g></svg>')


def variable_length(value):
    if not 0<=value<=0x0fffffff:
        raise ValueError("MIDI delta time is outside its representable range")
    result=[value&127]
    value>>=7
    while value:
        result.append(128|(value&127))
        value>>=7
    return bytes(reversed(result))


def pitch_midi(document):
    """Mono conditional F0 approximation, 1 ms ticks and explicit no-pitch gaps."""
    points=document["contour"]
    if not any(p["conditional_f0_hz"] is not None for p in points):
        raise ValueError("A supported conditional pitch trajectory is required for MIDI export")
    source=document["source"]
    origin,end=source["span"]
    rate=source["sample_rate"]
    steps=[b["sample"]-a["sample"] for a,b in zip(points,points[1:])]
    typical=round(median(steps)) if steps else round(rate*.02)
    tick=lambda sample: round(1000*(sample-origin)/rate)
    track=bytearray(b"\x00\xff\x51\x03\x0f\x42\x40") # tempo 1 s per quarter, 1000 PPQ
    for cc,val in [(101,0),(100,0),(6,2),(38,0),(101,127),(100,127)]:
        track.extend((0,0xB0,cc,val))
    current=None
    previous_sample=None
    last=0

    def emit(sample,event):
        nonlocal last
        time=tick(sample)
        track.extend(variable_length(time-last))
        track.extend(event)
        last=time

    for p in points:
        sample=p["sample"]
        if current is not None and sample-previous_sample>2*typical:
            emit(previous_sample+typical,(0x80,current,0))
            current=None
        hz=p["conditional_f0_hz"]
        if hz is None:
            if current is not None:
                emit(sample,(0x80,current,0))
                current=None
        else:
            target=69+12*log2(hz/440)
            neutral=round(target)
            if not 0<=neutral<=127:
                raise ValueError("Selected frequency exceeds standard MIDI's range")
            if current is not None and abs(target-current)>=1.98:
                emit(sample,(0x80,current,0))
                current=None
            reference=neutral if current is None else current
            bend=min(16383,max(0,round(8192+4096*(target-reference))))
            emit(sample,(0xE0,bend&127,bend>>7))
            if current is None:
                current=neutral
                emit(sample,(0x90,current,75))
        previous_sample=sample
    if current is not None:
        emit(min(end,previous_sample+typical),(0x80,current,0))
    track.extend(b"\x00\xff\x2f\x00")
    return b"MThd"+struct.pack(">IHHH",6,0,1,1000)+b"MTrk"+struct.pack(">I",len(track))+track
