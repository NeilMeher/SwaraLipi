"""Identity-clock WAV preparation and compact source-window waveform peaks."""
from hashlib import file_digest
from pathlib import Path
import wave

MAX_SECONDS = 15
MAX_AUDIO_BYTES = 128*1024*1024


def float_wav(path):
    from scipy.io import wavfile

    rate,samples=wavfile.read(path,mmap=True)
    if samples.dtype.kind!="f" or samples.dtype.itemsize not in {4,8} or samples.ndim not in {1,2}:
        raise ValueError("Expected an uncompressed PCM or IEEE float WAV recording")
    return rate,samples.reshape(len(samples),1) if samples.ndim==1 else samples


def describe(path):
    try:
        with wave.open(str(path),"rb") as f:
            rate,count,channels,width=f.getframerate(),f.getnframes(),f.getnchannels(),f.getsampwidth()
            encoding="integer-pcm"
    except wave.Error:
        rate,samples=float_wav(path)
        count,channels=samples.shape
        width=samples.dtype.itemsize
        encoding="ieee-float"
    if not 8000<=rate<=96000 or not count or not 1<=channels<=8 or width not in {1,2,3,4,8}:
        raise ValueError("Unsupported WAV metadata")
    with Path(path).open("rb") as stream:
        key=file_digest(stream,"sha256").hexdigest()
    return {"id":key,"sha256":key,"sample_rate":rate,"sample_count":count,
            "span":[0,min(count,12*rate)],"channels":channels,"sample_width":width,"audio_encoding":encoding}


def source_ref(metadata,start,end):
    if type(start) is not int or type(end) is not int or not 0<=start<end<=metadata["sample_count"]:
        raise ValueError("The selected view is outside the recording")
    if end-start>MAX_SECONDS*metadata["sample_rate"]:
        raise ValueError(f"Choose a view of at most {MAX_SECONDS} seconds")
    source={k:metadata[k] for k in ("id","sha256","sample_rate","sample_count")}
    source["span"]=[start,end]
    return source


def prepare(path,source,channel=None):
    import numpy as np

    start,end=source["span"]
    try:
        f=wave.open(str(path),"rb")
    except wave.Error:
        rate,data=float_wav(path)
        count,channels=data.shape
        check_clock(source,rate,count,channels,channel)
        pcm=np.array(data[start:end],dtype=np.float64)
        if not (np.isfinite(pcm).all() and np.max(np.abs(pcm))<=np.sqrt(np.finfo(np.float32).max)/max(1,len(pcm))):
            raise ValueError("Float WAV contains non-finite or unsupported sample magnitudes")
        return mix(pcm,source,channel,"IEEE float decode with sample-exact crop")
    with f:
        rate,count,channels,width=f.getframerate(),f.getnframes(),f.getnchannels(),f.getsampwidth()
        check_clock(source,rate,count,channels,channel)
        f.setpos(start)
        data=f.readframes(end-start)
    if len(data)!=(end-start)*channels*width:
        raise ValueError("Truncated PCM WAV")
    if width==3:
        bits=np.frombuffer(data,dtype=np.uint8).reshape(-1,3).astype(np.int32)
        packed=bits[:,0] | bits[:,1]<<8 | bits[:,2]<<16
        pcm=((packed^0x800000)-0x800000).astype(np.float32)/8388608
    elif width==1:
        pcm=(np.frombuffer(data,dtype=np.uint8).astype(np.float32)-128)/128
    else:
        pcm=np.frombuffer(data,dtype=f"<i{width}").astype(np.float32)/2**(8*width-1)
    return mix(pcm.reshape(-1,channels),source,channel,"PCM decode with sample-exact crop")


def check_clock(source,rate,count,channels,channel):
    if (rate,count)!=(source["sample_rate"],source["sample_count"]):
        raise ValueError("Recording clock mismatch")
    if channel is not None and (type(channel) is not int or not 0<=channel<channels):
        raise ValueError("Invalid WAV channel")


def mix(pcm,source,channel,preparation):
    settings={"mapping":"identity","original_span":source["span"],"sample_rate":source["sample_rate"],"sample_count":len(pcm),
              "channel_operation":"mean" if channel is None else "select","channel":channel,
              "input_channels":pcm.shape[1],"gain":1,"preparation":preparation}
    return (pcm.mean(axis=1) if channel is None else pcm[:,channel]),settings


def waveform(samples,start,limit=480):
    import numpy as np

    count=len(samples)
    edges=np.linspace(0,count,min(limit,count)+1,dtype=int)
    return [[int(start+a),int(start+b),round(float(samples[a:b].min()),5),
             round(float(samples[a:b].max()),5)] for a,b in zip(edges,edges[1:])]
