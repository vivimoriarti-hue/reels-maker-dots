"""Reels Maker: versions, scoped install, and smoke tests."""
import argparse
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".runtime"
PINS = {"hyperframes":"0.10.46", "gsap":"3.14.2"}
ASR = "1.2.1"
parser = argparse.ArgumentParser(description=__doc__)
for flag in ("install", "smoke", "render"):
    parser.add_argument("--"+flag, action="store_true")
args = parser.parse_args()

def call(argv, **kw):
    return subprocess.run([str(s) for s in argv], check=True, **kw)
def locate(*tools):
    return next((p for name in tools if (p := shutil.which(name))), None)
def version(cmd, arg):
    p = locate(cmd)
    if not p:
        return None
    cp = subprocess.run([p, arg], capture_output=True, text=True, timeout=20)
    return next(iter((cp.stdout or cp.stderr).splitlines()), "") if cp.returncode == 0 else None
def verify(video, seconds, width, height):
    p = call(["ffprobe","-v","error","-show_format","-show_streams","-of","json", video], capture_output=True, text=True)
    j=json.loads(p.stdout)
    vs=[s for s in j["streams"] if s["codec_type"]=="video"]
    a=[s for s in j["streams"] if s["codec_type"]=="audio"]
    assert len(vs)==1 and len(a)==1 and vs[0]["codec_name"]=="h264" and a[0]["codec_name"]=="aac", "Нужны H.264 + AAC"
    assert (vs[0]["width"],vs[0]["height"])==(width,height), "Неверный размер"
    assert abs(float(j["format"]["duration"])-seconds)<0.2, "Неверная длительность"
    met=call(["ffmpeg","-hide_banner","-i",video,"-vn","-af","volumedetect","-f","null","-"], capture_output=True,text=True)
    m=next((line.split("max_volume: ")[1].split()[0] for line in met.stderr.splitlines() if "max_volume:" in line), None)
    assert m is not None and -50 < float(m) < 0, "Тишина или сбой аудио"
    print(f"MP4 OK: {width}×{height}, {seconds}s, H.264/AAC, пик {m} dB; {video}")

brows = locate("chromium", "google-chrome","chromium-browser")
print(json.dumps({"python":sys.version.split()[0], "git":version("git","--version"),
  "node":version("node","--version"),"npm":version("npm","--version"),"ffmpeg":version("ffmpeg","-version"),
  "ffprobe":version("ffprobe","-version"),"blender":version("blender","--version"),"chromium":brows}, ensure_ascii=False, indent=2),flush=True)
if RUNTIME.is_symlink():
    sys.exit("Остановка: .runtime не должен быть символической ссылкой.")
bundle = sys.platform.startswith("linux") and platform.machine() == "x86_64"
pins = {**PINS, **({"@sparticuz/chromium":"158.0.1"} if bundle else {})}
js = RUNTIME / ("node-0.10.46" + ("-linux-x64" if bundle else ""))
venv = RUNTIME / ("asr-" + ASR)
if args.install:
    node = version("node","--version")
    if not node or int(node.lstrip("v").split(".")[0])<22 or not locate("npm"):
        sys.exit("Нужны Node.js 22+ и npm; система не изменена.")
    if sys.version_info < (3,10):
        sys.exit("Нужен Python 3.10+; система не изменена.")
    js.mkdir(parents=True,exist_ok=True)
    manifest=js/"package.json"
    desired={"name":"reels-maker-local","private":True,"dependencies":pins}
    if manifest.exists():
        if json.loads(manifest.read_text()) != desired:
            sys.exit("Локальный package.json отличается. Не перезаписываю.")
    else:
        manifest.write_text(json.dumps(desired,indent=2)+"\n")
    packages = js/"node_modules"
    if not all((packages/n/"package.json").is_file() and json.loads((packages/n/"package.json").read_text()).get("version")==v for n,v in pins.items()):
        call(["npm","install","--ignore-scripts","--no-audit","--no-fund","--registry=https://registry.npmjs.org","--cache",RUNTIME/"npm-cache"],cwd=js)
    if not (venv/"bin/python").is_file() and not (venv/"Scripts/python.exe").is_file():
        call([sys.executable,"-m","venv",venv])
    apy=venv/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    probe=subprocess.run([apy,"-c",f"from importlib.metadata import version; assert version('faster-whisper') == '{ASR}'"],capture_output=True)
    if probe.returncode:
        call([apy,"-m","pip","--isolated","install","--index-url","https://pypi.org/simple","--cache-dir",RUNTIME/"pip-cache","faster-whisper=="+ASR])
    call([apy,"-c","from faster_whisper import WhisperModel; from importlib.metadata import version; print('Faster-Whisper',version('faster-whisper'))"])
    print("Установлены или переиспользованы локальные пакеты. Модель и ASR на голосе ещё не проверены.")

if args.smoke or args.render:
    if not all(locate(x) for x in ("ffmpeg","ffprobe")):
        sys.exit("Проверка MP4 требует FFmpeg и FFprobe.")
    RUNTIME.mkdir(exist_ok=True)
    stamp=time.time_ns()
    if args.smoke:
        out=RUNTIME/f"smoke-{stamp}.mp4"
        call(["ffmpeg","-hide_banner","-loglevel","error","-n","-f","lavfi","-i",
              "testsrc2=size=360x640:rate=30","-f","lavfi","-i","sine=frequency=440:sample_rate=48000",
              "-t","6","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",out])
        verify(out,6,360,640)
    if args.render:
        cli=js/"node_modules/.bin/hyperframes"
        browser=os.environ.get("HYPERFRAMES_BROWSER_PATH")
        if not browser and brows:
            probe=subprocess.run([brows,"--version"], capture_output=True, timeout=15)
            if not probe.returncode:
                browser=brows
        if not browser and bundle and cli.exists():
            env_tmp = RUNTIME/"browser-cache"
            env_tmp.mkdir(exist_ok=True)
            result=call(["node","--input-type=module","-e",
                'import chromium from "@sparticuz/chromium"; console.log(await chromium.executablePath())'],
                cwd=js,env={**os.environ,"TMPDIR":str(env_tmp)},capture_output=True,text=True)
            browser=result.stdout.strip().splitlines()[-1]
        if not cli.exists() or not browser:
            sys.exit("Для HTML-рендера нужны локальный HyperFrames и установленный Chromium.")
        with tempfile.TemporaryDirectory(prefix="html-smoke-",dir=RUNTIME) as td:
            stage=Path(td)
            shutil.copyfile(ROOT/"smoke/index.html",stage/"index.html")
            shutil.copyfile(js/"node_modules/gsap/dist/gsap.min.js",stage/"gsap.min.js")
            visual=stage/"visual.mp4"
            env={**os.environ,"HYPERFRAMES_TELEMETRY_DISABLED":"1","HYPERFRAMES_BROWSER_PATH":browser,"XDG_CACHE_HOME":str(RUNTIME/"cache"),"XDG_CONFIG_HOME":str(RUNTIME/"config"),"HOME":str(RUNTIME/"render-home")}
            call([cli,"render","--output",visual,"--fps","30","--quality","draft"],env=env,cwd=stage)
            out=RUNTIME/f"render-{stamp}.mp4"
            call(["ffmpeg","-loglevel","error","-n","-i",visual,"-f","lavfi","-i","sine=frequency=440:sample_rate=48000","-map","0:v:0","-map","1:a:0","-shortest","-c:v","copy","-c:a","aac","-movflags","+faststart",out])
            verify(out,6,360,640)
