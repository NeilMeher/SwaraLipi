"""Assemble standalone static browser assets using authorized synthetic research fixtures."""
import argparse
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"engine"))
from analysis import compile_project
from audio import prepare,waveform
from backends import canonical,from_packet
from bootstrap import V,digest
from evidence import Packet
import json


def build(output, *, public=False):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    for asset in (ROOT/"web").iterdir():
        if asset.is_file():
            shutil.copyfile(asset,output/asset.name)
    bundle=V/"fixtures/demo"
    generated=output/"demos"
    generated.mkdir(exist_ok=True)
    items=json.loads((bundle/"index.json").read_bytes())["items"]
    for item in items:
        old=json.loads((bundle/item["analysis"]).read_bytes())
        attachment=json.loads((bundle/item["evidence"]).read_bytes())
        source=old["source"]
        wav=bundle/item["wave"]
        media=generated/item["wave"]
        shutil.copyfile(wav,media)
        pcm,prep=prepare(wav,source)
        p=Packet.from_record(attachment["packet"])
        evidence=from_packet(p,source,p.revision,digest({"source":"V original synthetic fixture"}),
                             preparation=prep,provenance=attachment["provenance"]["evidence_origin"])
        commands=[]
        if "sa_anchors" in old["analysis_inputs"]:
            commands.append({"op":"set_sa","anchors":old["analysis_inputs"]["sa_anchors"],"actor":"synthetic author"})
        for profile in old["analysis_inputs"].get("profiles",[]):
            commands.append({"op":"set_raga_profile","profile":{**profile,"reference":"Deliberately incorrect synthetic clue"}})
        commands.extend(old["analysis_inputs"]["corrections"])
        analysis=compile_project(evidence,waveform(pcm,0),commands)
        (generated/item["analysis"]).write_bytes(canonical(analysis))
        (generated/item["evidence"]).write_bytes(canonical(evidence))
    (generated/"index.json").write_bytes(canonical(items))
    if public:
        shutil.copyfile(output/"index.html",output/"studio.html")
        shutil.copyfile(output/"home.html",output/"index.html")
        (output/"home.html").unlink()
        shutil.copyfile(ROOT/"reports/studio-browser.png",output/"studio-preview.png")
        for name in ("LICENSE","NOTICE","THIRD_PARTY_NOTICES"):
            shutil.copyfile(ROOT/name,output/f"{name}.txt")
        config=json.loads((ROOT/"vercel.json").read_bytes())
        config["outputDirectory"]="."
        (output/"vercel.json").write_bytes(canonical(config))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,default=ROOT/"dist")
    p.add_argument("--public",action="store_true",help="Build a standalone site with the product homepage")
    args=p.parse_args()
    build(args.output,public=args.public)
    print(f"Static assets: {args.output}")
